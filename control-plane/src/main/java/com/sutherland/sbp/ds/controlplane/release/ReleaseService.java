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
import java.util.Collection;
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
 * Releases and infrastructure plans through the gates. A request runs one of the bank's workflows (release.yml or
 * terraform.yml), which opens a pull request; an approval is recorded against the pull request's head commit; the
 * pull request is merged, and so deployed by Argo CD or applied by the Terraform runner, only when {@link ReleasePolicy}
 * allows it. Every step lands in the audit trail.
 */
@Service
public class ReleaseService {

    private static final Logger log = LoggerFactory.getLogger(ReleaseService.class);

    /** What a user asks for: a release (release + commit), a promotion (fromEnvironment) or a rollback (rollbackTo). */
    public record ReleaseRequest(String release, String commit, String fromEnvironment, String rollbackTo) {
    }

    public record Requested(UUID id, String kind, String environment, String release, String commit, String fromEnvironment,
                            String cluster) {
    }

    /** A pull request waiting in a bank's repository (a release or an infrastructure plan), with the gates' decision now. */
    public record PullView(int number, String kind, String title, String url, String environment, String cluster,
                           String release, String commit, int destroys, int protectedDestroys, String requester,
                           boolean requestedThroughSbpDs, List<Store.Approval> approvals, boolean mergeable,
                           boolean waitingForWindow, Instant windowOpens, List<String> reasons, boolean merged) {
    }

    /** The gates for one pull request. */
    private interface Gate {
        Optional<String> refuse(String requester, String user);

        ReleasePolicy.Decision decide(String requester, Collection<String> approvedBy, Instant now);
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
        store.save(new Store.Request(id, bank.id(), env, null, kind, release, commit, from, user, now));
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
        store.audit(now, user, Action.REQUESTED, bank.id(), env, null, null, release,
                kind + (from != null ? " from " + from : "") + (commit != null ? " hub " + commit : "") + " request " + id);
        return new Requested(id, kind, env, release, commit, from, null);
    }

    /** Runs the Terraform runner's plan for a cluster; it opens a pull request with the plan for approval. */
    public Requested requestInfraPlan(String bankId, String cluster, String user) {
        Bank bank = properties.bank(bankId);
        reader.infraRules(bank, cluster);
        if (github.file(bank.repository(), "infra/" + cluster + "/infrastructure.yaml", bank.branch()).isEmpty()) {
            throw new ApiException(HttpStatus.CONFLICT, "cluster " + cluster + " has no infra/" + cluster
                    + "/infrastructure.yaml: describe its Terraform there first (docs/terraform-runner.md)");
        }
        UUID id = UUID.randomUUID();
        Instant now = clock.instant();
        store.save(new Store.Request(id, bank.id(), null, cluster, "infra-plan", null, null, null, user, now));
        Map<String, String> inputs = new LinkedHashMap<>();
        inputs.put("cluster", cluster);
        inputs.put("requested_by", user);
        inputs.put("request_id", id.toString());
        github.dispatch(bank.repository(), bank.terraformWorkflow(), bank.branch(), inputs);
        store.audit(now, user, Action.REQUESTED, bank.id(), null, cluster, null, null, "infrastructure plan request " + id);
        return new Requested(id, "infra-plan", null, null, null, null, cluster);
    }

    public List<PullView> pending(String bankId) {
        Bank bank = properties.bank(bankId);
        List<PullView> out = new ArrayList<>();
        for (PullRequest pr : github.openPulls(bank.repository())) {
            Optional<ReleasePull> rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels());
            if (rp.isPresent()) {
                out.add(view(bank, pr, rp.get()));
            }
        }
        return out;
    }

    public PullView approve(String bankId, int number, String user, String comment) {
        Bank bank = properties.bank(bankId);
        PullRequest pr = openSbpDsPull(bank, number);
        ReleasePull rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).orElseThrow();
        String requester = requester(bank, rp).orElseThrow(() -> new ApiException(HttpStatus.CONFLICT,
                "#" + number + " was not requested through SBP-DS, so nobody can vouch for who asked: request it again here"));
        Optional<String> refused = gate(bank, rp).refuse(requester, user);
        Instant now = clock.instant();
        if (refused.isPresent()) {
            audit(now, user, Action.APPROVAL_REFUSED, bank, rp, refused.get());
            throw new ApiException(HttpStatus.FORBIDDEN, refused.get());
        }
        store.approve(bank.id(), number, pr.headSha(), user, comment, now);
        audit(now, user, Action.APPROVED, bank, rp, "head " + pr.headSha() + (comment == null || comment.isBlank() ? "" : ": " + comment));
        github.comment(bank.repository(), number, "Approved in SBP-DS by " + user + " for commit " + pr.headSha()
                + (comment == null || comment.isBlank() ? "." : ": " + comment));
        return mergeIfAllowed(bank, pr, rp, "approval by " + user);
    }

    public PullView reject(String bankId, int number, String user, String reason) {
        Bank bank = properties.bank(bankId);
        PullRequest pr = openSbpDsPull(bank, number);
        ReleasePull rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).orElseThrow();
        if (reason == null || reason.isBlank()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "say why it is rejected");
        }
        github.comment(bank.repository(), number, "Rejected in SBP-DS by " + user + ": " + reason);
        github.close(bank.repository(), number);
        audit(clock.instant(), user, Action.REJECTED, bank, rp, reason);
        return view(bank, pr, rp);
    }

    /** Merges now if the gates allow (for a window that has opened since the approval). */
    public PullView merge(String bankId, int number, String user) {
        Bank bank = properties.bank(bankId);
        PullRequest pr = openSbpDsPull(bank, number);
        ReleasePull rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels()).orElseThrow();
        return mergeIfAllowed(bank, pr, rp, "merge asked by " + user);
    }

    /** Merges approved pull requests whose change window has opened. */
    @Scheduled(fixedDelayString = "${sbp-ds.merge-check-interval:PT5M}", initialDelayString = "${sbp-ds.merge-check-interval:PT5M}")
    public void mergeWaiting() {
        for (Bank bank : properties.banks()) {
            try {
                for (PullRequest pr : github.openPulls(bank.repository())) {
                    Optional<ReleasePull> rp = ReleasePull.of(pr.number(), pr.headRef(), pr.body(), pr.labels());
                    if (rp.isPresent() && view(bank, pr, rp.get()).mergeable()) {
                        mergeIfAllowed(bank, pr, rp.get(), "change window open");
                    }
                }
            } catch (RuntimeException e) {
                log.warn("merge check for {} failed: {}", bank.id(), e.getMessage());
            }
        }
    }

    private PullView mergeIfAllowed(Bank bank, PullRequest pr, ReleasePull rp, String why) {
        PullView v = view(bank, pr, rp);
        if (!v.mergeable()) {
            return v;
        }
        Instant now = clock.instant();
        try {
            github.merge(bank.repository(), pr.number(), pr.headSha(), pr.title());
        } catch (GitHubException e) {
            audit(now, "sbp-ds", Action.MERGE_FAILED, bank, rp, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "approved, but GitHub refused the merge: " + e.getMessage());
        }
        audit(now, "sbp-ds", Action.MERGED, bank, rp,
                why + "; approvals " + v.approvals().stream().map(Store.Approval::approver).toList() + "; head " + pr.headSha());
        return new PullView(v.number(), v.kind(), v.title(), v.url(), v.environment(), v.cluster(), v.release(), v.commit(),
                v.destroys(), v.protectedDestroys(), v.requester(), v.requestedThroughSbpDs(), v.approvals(), true, false, null,
                List.of(), true);
    }

    private PullView view(Bank bank, PullRequest pr, ReleasePull rp) {
        Optional<String> requester = requester(bank, rp);
        List<Store.Approval> approvals = store.approvals(bank.id(), pr.number(), pr.headSha());
        ReleasePolicy.Decision d = gate(bank, rp).decide(requester.orElse(null),
                approvals.stream().map(Store.Approval::approver).toList(), clock.instant());
        return new PullView(pr.number(), rp.kind().name().toLowerCase(java.util.Locale.ROOT), pr.title(), pr.url(),
                rp.environment(), rp.cluster(), rp.release(), rp.commit(), rp.destroys(), rp.protectedDestroys(),
                requester.orElse(rp.requester()), requester.isPresent(), approvals, d.mergeable(), d.waitingForWindow(),
                d.windowOpens().orElse(null), d.reasons(), pr.merged());
    }

    private Gate gate(Bank bank, ReleasePull rp) {
        if (rp.kind() == ReleasePull.Kind.INFRA) {
            List<EnvironmentRules> members = reader.infraRules(bank, rp.cluster());
            return new Gate() {
                @Override
                public Optional<String> refuse(String requester, String user) {
                    return ReleasePolicy.refuseInfraApproval(members, requester, user);
                }

                @Override
                public ReleasePolicy.Decision decide(String requester, Collection<String> approvedBy, Instant now) {
                    return ReleasePolicy.decideInfra(members, requester, approvedBy, rp.protectedDestroys(), now);
                }
            };
        }
        EnvironmentRules rules = reader.rules(bank, rp.environment());
        return new Gate() {
            @Override
            public Optional<String> refuse(String requester, String user) {
                return ReleasePolicy.refuseApproval(rules, requester, user);
            }

            @Override
            public ReleasePolicy.Decision decide(String requester, Collection<String> approvedBy, Instant now) {
                return ReleasePolicy.decide(rules, requester, approvedBy, now);
            }
        };
    }

    private void audit(Instant at, String actor, Action action, Bank bank, ReleasePull rp, String detail) {
        store.audit(at, actor, action, bank.id(), rp.environment(), rp.cluster(), rp.number(), rp.release(), detail);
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
                .filter(r -> r.bank().equals(bank.id()))
                .filter(r -> rp.kind() == ReleasePull.Kind.INFRA
                        ? rp.cluster().equals(r.cluster()) && "infra-plan".equals(r.kind())
                        : rp.environment().equals(r.environment()) && !"infra-plan".equals(r.kind()))
                .map(Store.Request::requestedBy);
    }

    private PullRequest openSbpDsPull(Bank bank, int number) {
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
            throw new ApiException(HttpStatus.CONFLICT, "#" + number + " was not opened by SBP-DS's release or Terraform workflow");
        }
        return pr;
    }
}
