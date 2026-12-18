package com.sutherland.sbp.ds.cli;

import java.io.PrintStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** The control plane's answers, printed for people. --json prints them as they came. */
final class Print {

    private Print() {
    }

    static void result(PrintStream out, String cmd, Object r) {
        switch (cmd) {
            case "whoami" -> {
                Map<?, ?> m = (Map<?, ?>) r;
                out.println(m.get("name") + " " + m.get("roles"));
            }
            case "banks" -> table(out, rows(r), "id", "repository", "branch", "argocd");
            case "status" -> {
                List<Map<String, Object>> rows = new ArrayList<>();
                for (Map<?, ?> e : rows(r)) {
                    Map<String, Object> row = new java.util.LinkedHashMap<>();
                    row.put("environment", e.get("name"));
                    row.put("cloud", e.get("cloud"));
                    row.put("release", Boolean.TRUE.equals(e.get("planned")) ? "planned" : e.get("release"));
                    row.put("hub commit", shortSha(e.get("commit")));
                    Map<?, ?> argo = (Map<?, ?>) e.get("argocd");
                    row.put("argo cd", argo == null ? "-" : argo.get("sync") + "/" + argo.get("health"));
                    row.put("gates", gates(e));
                    rows.add(row);
                }
                table(out, rows, "environment", "cloud", "release", "hub commit", "argo cd", "gates");
            }
            case "history" -> table(out, rows(r), "release", "commit", "at", "author", "message");
            case "clusters" -> {
                List<Map<String, Object>> rows = new ArrayList<>();
                for (Map<?, ?> c : rows(r)) {
                    Map<String, Object> row = new java.util.LinkedHashMap<>();
                    row.put("cluster", c.get("name"));
                    row.put("cloud", c.get("cloud"));
                    row.put("environments", c.get("environments"));
                    row.put("terraform", Boolean.TRUE.equals(c.get("infrastructure")) ? "infra/" + c.get("name") + "/" : "-");
                    Object plan = c.get("approvedPlan");
                    row.put("last approved plan", plan instanceof Map<?, ?> p ? String.valueOf(p.get("counts")) : "-");
                    rows.add(row);
                }
                table(out, rows, "cluster", "cloud", "environments", "terraform", "last approved plan");
            }
            case "plan-infra" -> {
                Map<?, ?> m = (Map<?, ?>) r;
                out.println("Requested an infrastructure plan for cluster " + m.get("cluster") + " (request " + m.get("id") + ").");
                out.println("The Terraform runner plans and opens a pull request; see 'sbp-ds pending'. Merging it applies exactly that plan.");
            }
            case "release", "promote", "rollback" -> {
                Map<?, ?> m = (Map<?, ?>) r;
                out.println("Requested " + m.get("kind") + " to " + m.get("environment")
                        + (m.get("release") != null ? ": release " + m.get("release") + ", hub " + shortSha(m.get("commit")) : "")
                        + (m.get("fromEnvironment") != null ? " from " + m.get("fromEnvironment") : "")
                        + " (request " + m.get("id") + ").");
                out.println("The release workflow builds what is missing and opens a pull request; see 'sbp-ds pending'.");
            }
            case "pending" -> {
                List<Map<?, ?>> pulls = rows(r);
                if (pulls.isEmpty()) {
                    out.println("No release pull requests waiting.");
                }
                for (Map<?, ?> p : pulls) {
                    pull(out, p);
                }
            }
            case "approve", "reject", "merge" -> pull(out, (Map<?, ?>) r);
            case "audit" -> table(out, rows(r), "at", "actor", "action", "environment", "pull", "release", "detail");
            default -> out.println(r);
        }
    }

    private static void pull(PrintStream out, Map<?, ?> p) {
        String state = Boolean.TRUE.equals(p.get("merged")) ? "MERGED (Argo CD deploys it)"
                : Boolean.TRUE.equals(p.get("mergeable")) ? "ready to merge"
                : Boolean.TRUE.equals(p.get("waitingForWindow")) ? "approved, waiting for the change window (" + p.get("windowOpens") + ")"
                : "waiting";
        out.println("#" + p.get("number") + " " + p.get("title") + "  [" + state + "]");
        if ("infra".equals(p.get("kind")) && p.get("protectedDestroys") instanceof Number n && n.intValue() > 0) {
            out.println("    DELETES OR REPLACES data or platform resources: two approvers needed");
        }
        out.println("    requested by " + p.get("requester")
                + (Boolean.TRUE.equals(p.get("requestedThroughSbpDs")) ? "" : " (not through SBP-DS)") + "; " + p.get("url"));
        List<Map<?, ?>> approvals = rows(p.get("approvals"));
        if (!approvals.isEmpty()) {
            out.println("    approved by " + approvals.stream().map(a -> String.valueOf(a.get("approver"))).toList());
        }
        if (p.get("reasons") instanceof List<?> reasons) {
            for (Object x : reasons) {
                out.println("    - " + x);
            }
        }
    }

    private static String gates(Map<?, ?> e) {
        List<String> g = new ArrayList<>();
        if (e.get("approvers") instanceof List<?> a && !a.isEmpty()) {
            g.add("approvers " + String.join(", ", a.stream().map(String::valueOf).toList()));
        }
        if (e.get("changeWindows") instanceof List<?> w && !w.isEmpty()) {
            g.add("windows " + String.join("; ", w.stream().map(String::valueOf).toList()));
        }
        return g.isEmpty() ? "-" : String.join("; ", g);
    }

    static String shortSha(Object sha) {
        String s = sha == null ? "-" : String.valueOf(sha);
        return s.length() > 12 ? s.substring(0, 12) : s;
    }

    @SuppressWarnings("unchecked")
    private static <T extends Map<?, ?>> List<T> rows(Object r) {
        List<T> out = new ArrayList<>();
        if (r instanceof List<?> l) {
            for (Object x : l) {
                out.add((T) x);
            }
        }
        return out;
    }

    private static void table(PrintStream out, List<? extends Map<?, ?>> rows, String... cols) {
        if (rows.isEmpty()) {
            out.println("(none)");
            return;
        }
        int[] w = new int[cols.length];
        List<String[]> cells = new ArrayList<>();
        for (int i = 0; i < cols.length; i++) {
            w[i] = cols[i].length();
        }
        for (Map<?, ?> row : rows) {
            String[] c = new String[cols.length];
            for (int i = 0; i < cols.length; i++) {
                Object v = row.get(cols[i]);
                c[i] = v == null ? "-" : cols[i].equals("commit") ? shortSha(v) : String.valueOf(v);
                w[i] = Math.min(Math.max(w[i], c[i].length()), 60);
            }
            cells.add(c);
        }
        StringBuilder head = new StringBuilder();
        for (int i = 0; i < cols.length; i++) {
            head.append(pad(cols[i].toUpperCase(java.util.Locale.ROOT), w[i], i == cols.length - 1));
        }
        out.println(head.toString().stripTrailing());
        for (String[] c : cells) {
            StringBuilder line = new StringBuilder();
            for (int i = 0; i < cols.length; i++) {
                String v = c[i].length() > 60 ? c[i].substring(0, 57) + "..." : c[i];
                line.append(pad(v, w[i], i == cols.length - 1));
            }
            out.println(line.toString().stripTrailing());
        }
    }

    private static String pad(String s, int w, boolean last) {
        return last ? s : s + " ".repeat(Math.max(1, w - s.length() + 2));
    }
}
