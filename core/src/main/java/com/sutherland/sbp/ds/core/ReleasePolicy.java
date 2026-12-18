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
        if (env.planned()) {
            return new Decision(false, false, Optional.empty(), List.of(env.name() + " is planned"));
        }
        List<String> reasons = new ArrayList<>();
        long valid = requester == null ? 0 : distinct(approvedBy).stream().filter(a -> refuseApproval(env, requester, a).isEmpty()).count();
        if (requester == null || requester.isBlank()) {
            reasons.add(UNKNOWN_REQUESTER);
        } else if (valid == 0) {
            reasons.add(env.production()
                    ? "needs an approval from a named approver other than the requester"
                    : env.name().equals("dev") ? "needs an approval" : "needs an approval from someone other than the requester");
        }
        return withWindows(reasons, env.windows(), now);
    }

    /**
     * The gates on an infrastructure plan for a cluster, from the environments it holds (planned ones too: a
     * production cluster is built before it goes live). Never approved by the requester, in any environment. A
     * cluster holding prod or DR needs a named approver of those environments, inside one of their change windows.
     * A plan that deletes or replaces data or platform resources needs two approvers.
     */
    public static Optional<String> refuseInfraApproval(List<EnvironmentRules> members, String requester, String user) {
        if (same(user, requester)) {
            return Optional.of("the requester cannot approve their own infrastructure plan (four eyes)");
        }
        List<String> named = infraApprovers(members);
        if (members.stream().anyMatch(EnvironmentRules::production) && named.stream().noneMatch(a -> same(a, user))) {
            return Optional.of(user + " is not a named approver for this production cluster (env.yaml approvers: "
                    + String.join(", ", named) + ")");
        }
        return Optional.empty();
    }

    public static Decision decideInfra(List<EnvironmentRules> members, String requester, Collection<String> approvedBy,
                                       int protectedDestroys, Instant now) {
        List<String> reasons = new ArrayList<>();
        int required = protectedDestroys > 0 ? 2 : 1;
        long valid = requester == null ? 0
                : distinct(approvedBy).stream().filter(a -> refuseInfraApproval(members, requester, a).isEmpty()).count();
        if (requester == null || requester.isBlank()) {
            reasons.add(UNKNOWN_REQUESTER);
        } else if (valid < required) {
            reasons.add("needs " + (required - valid) + " more approval" + (required - valid > 1 ? "s" : "")
                    + (members.stream().anyMatch(EnvironmentRules::production) ? " from a named approver" : "")
                    + " other than the requester" + (required == 2 ? " (the plan deletes or replaces data or platform resources)" : ""));
        }
        List<ChangeWindow> windows = members.stream().filter(EnvironmentRules::production)
                .flatMap(m -> m.windows().stream()).toList();
        return withWindows(reasons, windows, now);
    }

    private static final String UNKNOWN_REQUESTER = "not requested through SBP-DS, so the requester is unknown: request it again through SBP-DS";

    private static List<String> infraApprovers(List<EnvironmentRules> members) {
        return members.stream().filter(EnvironmentRules::production).flatMap(m -> m.approvers().stream()).distinct().toList();
    }

    private static Set<String> distinct(Collection<String> names) {
        Set<String> out = new LinkedHashSet<>();
        names.forEach(n -> out.add(n.trim().toLowerCase(Locale.ROOT)));
        return out;
    }

    private static Decision withWindows(List<String> reasons, List<ChangeWindow> windows, Instant now) {
        boolean inWindow = windows.isEmpty() || windows.stream().anyMatch(w -> w.contains(now));
        Optional<Instant> opens = Optional.empty();
        boolean approvalsOk = reasons.isEmpty();
        if (!inWindow) {
            opens = windows.stream().map(w -> w.nextOpening(now)).min(Comparator.naturalOrder());
            reasons.add("outside the change windows (" + String.join("; ", windows.stream().map(ChangeWindow::toString).toList())
                    + "); the next opens at " + opens.map(Instant::toString).orElse("?"));
        }
        return new Decision(reasons.isEmpty(), approvalsOk && !inWindow, opens, reasons);
    }

    static boolean same(String a, String b) {
        return a != null && b != null && a.trim().equalsIgnoreCase(b.trim());
    }
}
