package com.sutherland.sbp.ds.core;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;

/**
 * The gates on a release pull request. SBP-DS merges a release pull request only when this says so.
 *
 * <ul>
 *   <li>dev: one approval; the requester may approve their own release.</li>
 *   <li>demo: one approval by someone other than the requester.</li>
 *   <li>prod and dr: one approval by a named approver in env.yaml {@code approvers} who is not the requester
 *       (env.yaml names at least two, so either can approve the other's request), inside a change window.</li>
 *   <li>Any environment with {@code changeWindows} merges only inside one.</li>
 *   <li>A planned environment never merges.</li>
 * </ul>
 * Names compare without regard to case.
 */
public final class ReleasePolicy {

    private ReleasePolicy() {
    }

    /** The outcome for one pull request now. */
    public record Decision(boolean mergeable, boolean waitingForWindow, Optional<Instant> windowOpens, List<String> reasons) {
        public Decision {
            reasons = List.copyOf(reasons);
        }
    }

    /** Why this user may not approve this request, or empty if they may. */
    public static Optional<String> refuseApproval(EnvironmentRules env, String requester, String user) {
        if (env.planned()) {
            return Optional.of(env.name() + " is planned: nothing is released to it yet");
        }
        if (!env.name().equals("dev") && same(user, requester)) {
            return Optional.of("the requester cannot approve their own release to " + env.name() + " (four eyes)");
        }
        if (env.production() && env.approvers().stream().noneMatch(a -> same(a, user))) {
            return Optional.of(user + " is not a named approver for " + env.name() + " (env.yaml approvers: "
                    + String.join(", ", env.approvers()) + ")");
        }
        return Optional.empty();
    }

    /** Whether the pull request may be merged now, given who has approved it. */
    public static Decision decide(EnvironmentRules env, String requester, Collection<String> approvedBy, Instant now) {
        List<String> reasons = new ArrayList<>();
        if (env.planned()) {
            return new Decision(false, false, Optional.empty(), List.of(env.name() + " is planned"));
        }
        if (requester == null || requester.isBlank()) {
            reasons.add("not requested through SBP-DS, so the requester is unknown: request it again through SBP-DS");
        }
        Set<String> valid = new LinkedHashSet<>();
        for (String a : approvedBy) {
            if (requester != null && refuseApproval(env, requester, a).isEmpty()) {
                valid.add(a.toLowerCase(Locale.ROOT));
            }
        }
        if (valid.isEmpty()) {
            reasons.add(env.production()
                    ? "needs an approval from a named approver other than the requester"
                    : env.name().equals("dev") ? "needs an approval" : "needs an approval from someone other than the requester");
        }
        boolean inWindow = env.windows().isEmpty() || env.windows().stream().anyMatch(w -> w.contains(now));
        Optional<Instant> opens = Optional.empty();
        if (!inWindow) {
            opens = env.windows().stream().map(w -> w.nextOpening(now)).min(Comparator.naturalOrder());
            reasons.add("outside the change windows (" + String.join("; ", env.windows().stream().map(ChangeWindow::toString).toList())
                    + "); the next opens at " + opens.map(Instant::toString).orElse("?"));
        }
        boolean approvalsOk = reasons.stream().noneMatch(r -> r.startsWith("needs") || r.startsWith("not requested"));
        return new Decision(reasons.isEmpty(), approvalsOk && !inWindow, opens, reasons);
    }

    static boolean same(String a, String b) {
        return a != null && b != null && a.trim().equalsIgnoreCase(b.trim());
    }
}
