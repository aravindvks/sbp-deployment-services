package com.sutherland.sbp.ds.controlplane.release;

import com.sutherland.sbp.ds.controlplane.ApiException;
import com.sutherland.sbp.ds.controlplane.SbpDsProperties;
import com.sutherland.sbp.ds.controlplane.SbpDsProperties.Bank;
import com.sutherland.sbp.ds.controlplane.github.GitHubClient;
import com.sutherland.sbp.ds.controlplane.github.GitHubClient.PullRequest;
import com.sutherland.sbp.ds.controlplane.github.GitHubException;
import com.sutherland.sbp.ds.controlplane.store.Store;
import com.sutherland.sbp.ds.controlplane.store.Store.Action;
import com.sutherland.sbp.ds.core.EnvironmentRules;
import com.sutherland.sbp.ds.core.ReleasePolicy;
import com.sutherland.sbp.ds.core.ReleasePull;
import com.sutherland.sbp.ds.core.Versions;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

/**
 * Releases through the gates. A request runs the bank's release workflow (which opens a release pull request); an
 * approval is recorded against the pull request's head commit; the pull request is merged, and so deployed by Argo
 * CD, only when {@link ReleasePolicy} allows it. Every step lands in the audit trail.
 */
@Service
public class ReleaseService {

    private static final Logger log = LoggerFactory.getLogger(ReleaseService.class);

    /** What a user asks for: a release (release + commit), a promotion (fromEnvironment) or a rollback (rollbackTo). */
    public record ReleaseRequest(String release, String commit, String fromEnvironment, String rollbackTo) {
    }

    public record Requested(UUID id, String kind, String environment, String release, String commit, String fromEnvironment) {
    }

    /** A release pull request waiting in a bank's repository, with the gates' decision now. */
    public record PullView(int number, String title, String url, String environment, String release, String commit,
                           String requester, boolean requestedThroughSbpDs, List<Store.Approval> approvals,
                           boolean mergeable, boolean waitingForWindow, Instant windowOpens, List<String> reasons,
                           boolean merged) {
    }

    private final SbpDsProperties properties;
    private final GitHubClient github;
    private final BankReader reader;
    private final Store store;
    private final Clock clock;

    public ReleaseService(SbpDsProperties properties, GitHubClient github, BankReader reader, Store store, Clock clock) {
        this.properties = properties;
        this.github = github;
        this.reader = reader;
        this.store = store;
        this.clock = clock;
    }

    public Requested request(String bankId, String env, ReleaseRequest req, String user) {
        Bank bank = properties.bank(bankId);
        EnvironmentRules rules = reader.rules(bank, env);
        if (rules.planned()) {
            throw new ApiException(HttpStatus.CONFLICT, env + " is planned: nothing is released to it yet");
        }
        String kind;
        String release = null;
        String commit = null;
        String from = null;
        int given = (req.fromEnvironment() != null ? 1 : 0) + (req.rollbackTo() != null ? 1 : 0)
                + (req.release() != null || req.commit() != null ? 1 : 0);
        if (given != 1) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "give release and commit, or fromEnvironment, or rollbackTo");
        }
        if (req.fromEnvironment() != null) {
            kind = "promote";
            from = req.fromEnvironment();
            if (from.equals(env) || !EnvironmentRules.ENVIRONMENTS.contains(from)) {
                throw new ApiException(HttpStatus.BAD_REQUEST, "fromEnvironment must be another of " + EnvironmentRules.ENVIRONMENTS);
            }
        } else if (req.rollbackTo() != null) {
            kind = "rollback";
            release = req.rollbackTo();
            String wanted = release;
            commit = reader.history(bank, env, 50).stream().filter(h -> h.release().equals(wanted)).map(BankReader.HistoryEntry::commit)
                    .findFirst().orElseThrow(() -> new ApiException(HttpStatus.NOT_FOUND,
                            env + " has not run release " + wanted + " in its recent history"));
        } else {
            kind = "release";
            release = req.release();
            commit = req.commit();
            try {
                Versions.requireRelease(release);
                Versions.requireCommit(commit);
            } catch (IllegalArgumentException e) {
                throw new ApiException(HttpStatus.BAD_REQUEST, e.getMessage());
            }
        }
        UUID id = UUID.randomUUID();
        Instant now = clock.instant();
        store.save(new Store.Request(id, bank.id(), env, kind, release, commit, from, user, now));
        Map<String, String> inputs = new LinkedHashMap<>();
        inputs.put("environment", env);
        if (release != null) {
            inputs.put("release", release);
            inputs.put("hub_commit", commit);
        }
        if (from != null) {
            inputs.put("from_environment", from);
        }
        inputs.put("requested_by", user);
        inputs.put("request_id", id.toString());
        github.dispatch(bank.repository(), bank.workflow(), bank.branch(), inputs);
        store.audit(now, user, Action.REQUESTED, bank.id(), env, null, release,
                kind + (from != null ? " from " + from : "") + (commit != null ? " hub " + commit : "") + " request " + id);
        return new Requested(id, kind, env, release, commit, from);
    }

    public List<PullView> pending(String bankId) {
        Bank bank = properties.bank(bankId);
        List<PullView> out = new ArrayList<>();
        for (PullRequest pr : github.openPulls(bank.repository())) {
            Optional<ReleasePull> rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels());
            if (rp.isPresent()) {
                out.add(view(bank, pr, rp.get(), reader.rules(bank, rp.get().environment())));
            }
        }
        return out;
    }

    public PullView approve(String bankId, int number, String user, String comment) {
        Bank bank = properties.bank(bankId);
        PullRequest pr = openReleasePull(bank, number);
        ReleasePull rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).orElseThrow();
        EnvironmentRules rules = reader.rules(bank, rp.environment());
        String requester = requester(bank, rp).orElseThrow(() -> new ApiException(HttpStatus.CONFLICT,
                "#" + number + " was not requested through SBP-DS, so nobody can vouch for who asked: request it again here"));
        Optional<String> refused = ReleasePolicy.refuseApproval(rules, requester, user);
        Instant now = clock.instant();
        if (refused.isPresent()) {
            store.audit(now, user, Action.APPROVAL_REFUSED, bank.id(), rp.environment(), number, rp.release(), refused.get());
            throw new ApiException(HttpStatus.FORBIDDEN, refused.get());
        }
        store.approve(bank.id(), number, pr.headSha(), user, comment, now);
        store.audit(now, user, Action.APPROVED, bank.id(), rp.environment(), number, rp.release(),
                "head " + pr.headSha() + (comment == null || comment.isBlank() ? "" : ": " + comment));
        github.comment(bank.repository(), number, "Approved in SBP-DS by " + user + " for commit " + pr.headSha()
                + (comment == null || comment.isBlank() ? "." : ": " + comment));
        return mergeIfAllowed(bank, pr, rp, rules, "approval by " + user);
    }

    public PullView reject(String bankId, int number, String user, String reason) {
        Bank bank = properties.bank(bankId);
        PullRequest pr = openReleasePull(bank, number);
        ReleasePull rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).orElseThrow();
        if (reason == null || reason.isBlank()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "say why the release is rejected");
        }
        github.comment(bank.repository(), number, "Rejected in SBP-DS by " + user + ": " + reason);
        github.close(bank.repository(), number);
        store.audit(clock.instant(), user, Action.REJECTED, bank.id(), rp.environment(), number, rp.release(), reason);
        return view(bank, pr, rp, reader.rules(bank, rp.environment()));
    }

    /** Merges now if the gates allow (for a window that has opened since the approval). */
    public PullView merge(String bankId, int number, String user) {
        Bank bank = properties.bank(bankId);
        PullRequest pr = openReleasePull(bank, number);
        ReleasePull rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).orElseThrow();
        return mergeIfAllowed(bank, pr, rp, reader.rules(bank, rp.environment()), "merge asked by " + user);
    }

    /** Merges approved release pull requests whose change window has opened. */
    @Scheduled(fixedDelayString = "${sbp-ds.merge-check-interval:PT5M}", initialDelayString = "${sbp-ds.merge-check-interval:PT5M}")
    public void mergeWaiting() {
        for (Bank bank : properties.banks()) {
            try {
                for (PullRequest pr : github.openPulls(bank.repository())) {
                    Optional<ReleasePull> rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels());
                    if (rp.isPresent()) {
                        EnvironmentRules rules = reader.rules(bank, rp.get().environment());
                        if (view(bank, pr, rp.get(), rules).mergeable()) {
                            mergeIfAllowed(bank, pr, rp.get(), rules, "change window open");
                        }
                    }
                }
            } catch (RuntimeException e) {
                log.warn("merge check for {} failed: {}", bank.id(), e.getMessage());
            }
        }
    }

    private PullView mergeIfAllowed(Bank bank, PullRequest pr, ReleasePull rp, EnvironmentRules rules, String why) {
        PullView v = view(bank, pr, rp, rules);
        if (!v.mergeable()) {
            return v;
        }
        Instant now = clock.instant();
        try {
            github.merge(bank.repository(), pr.number(), pr.headSha(), pr.title());
        } catch (GitHubException e) {
            store.audit(now, "sbp-ds", Action.MERGE_FAILED, bank.id(), rp.environment(), pr.number(), rp.release(), e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "approved, but GitHub refused the merge: " + e.getMessage());
        }
        store.audit(now, "sbp-ds", Action.MERGED, bank.id(), rp.environment(), pr.number(), rp.release(),
                why + "; approvals " + v.approvals().stream().map(Store.Approval::approver).toList() + "; head " + pr.headSha());
        return new PullView(v.number(), v.title(), v.url(), v.environment(), v.release(), v.commit(), v.requester(),
                v.requestedThroughSbpDs(), v.approvals(), true, false, null, List.of(), true);
    }

    private PullView view(Bank bank, PullRequest pr, ReleasePull rp, EnvironmentRules rules) {
        Optional<String> requester = requester(bank, rp);
        List<Store.Approval> approvals = store.approvals(bank.id(), pr.number(), pr.headSha());
        ReleasePolicy.Decision d = ReleasePolicy.decide(rules, requester.orElse(null),
                approvals.stream().map(Store.Approval::approver).toList(), clock.instant());
        return new PullView(pr.number(), pr.title(), pr.url(), rp.environment(), rp.release(), rp.commit(),
                requester.orElse(rp.requester()), requester.isPresent(), approvals, d.mergeable(), d.waitingForWindow(),
                d.windowOpens().orElse(null), d.reasons(), pr.merged());
    }

    /** The requester from the control plane's own record; the name written in the pull request is not trusted. */
    private Optional<String> requester(Bank bank, ReleasePull rp) {
        UUID id;
        try {
            id = rp.requestId() == null ? null : UUID.fromString(rp.requestId());
        } catch (IllegalArgumentException e) {
            id = null;
        }
        if (id == null) {
            return Optional.empty();
        }
        return store.request(id)
                .filter(r -> r.bank().equals(bank.id()) && r.environment().equals(rp.environment()))
                .map(Store.Request::requestedBy);
    }

    private PullRequest openReleasePull(Bank bank, int number) {
        PullRequest pr;
        try {
            pr = github.pull(bank.repository(), number);
        } catch (GitHubException e) {
            throw new ApiException(e.status() == 404 ? HttpStatus.NOT_FOUND : HttpStatus.BAD_GATEWAY, e.getMessage());
        }
        if (!"open".equals(pr.state())) {
            throw new ApiException(HttpStatus.CONFLICT, "#" + number + " is " + (pr.merged() ? "merged" : pr.state()));
        }
        if (ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).isEmpty()) {
            throw new ApiException(HttpStatus.CONFLICT, "#" + number + " is not a release pull request from SBP-DS's release workflow");
        }
        return pr;
    }
}
