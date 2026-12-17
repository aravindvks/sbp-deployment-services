package com.sutherland.sbp.ds.core;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * What the gates need from one environment's env.yaml: whether it is planned, its approvers and its change windows.
 * The generator (generator/generate.py) has already checked the file; this reads it.
 */
public record EnvironmentRules(String name, boolean planned, String cloud, List<String> approvers, List<ChangeWindow> windows) {

    public static final List<String> ENVIRONMENTS = List.of("dev", "demo", "prod", "dr");
    public static final Set<String> PRODUCTION = Set.of("prod", "dr");

    public EnvironmentRules {
        if (!ENVIRONMENTS.contains(name)) {
            throw new IllegalArgumentException("environment must be one of " + ENVIRONMENTS);
        }
        approvers = List.copyOf(approvers);
        windows = List.copyOf(windows);
    }

    public boolean production() {
        return PRODUCTION.contains(name);
    }

    /** From env.yaml, parsed into maps and lists (SnakeYAML, or {@link Json} for tests). */
    public static EnvironmentRules from(String name, Map<?, ?> env) {
        List<String> approvers = new ArrayList<>();
        if (env.get("approvers") instanceof List<?> list) {
            list.forEach(a -> approvers.add(String.valueOf(a)));
        }
        List<ChangeWindow> windows = new ArrayList<>();
        if (env.get("changeWindows") instanceof List<?> list) {
            for (Object w : list) {
                if (!(w instanceof Map<?, ?> m)) {
                    throw new IllegalArgumentException("changeWindows entries must be mappings");
                }
                windows.add(ChangeWindow.parse(m));
            }
        }
        return new EnvironmentRules(name, Boolean.TRUE.equals(env.get("planned")), String.valueOf(env.get("cloud")),
                approvers, windows);
    }
}
