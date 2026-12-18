package com.sutherland.sbp.ds.controlplane.release;

import com.sutherland.sbp.ds.controlplane.ApiException;
import com.sutherland.sbp.ds.controlplane.SbpDsProperties.Bank;
import com.sutherland.sbp.ds.controlplane.argocd.ArgoCdClient;
import com.sutherland.sbp.ds.controlplane.github.GitHubClient;
import com.sutherland.sbp.ds.core.ChangeWindow;
import com.sutherland.sbp.ds.core.EnvironmentRules;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;

/** Reads a bank's environments repository on its main branch: what each environment runs and its gates. */
@Component
public class BankReader {

    /** One environment as Git says it is, with Argo CD's view when configured. */
    public record EnvironmentState(String name, String cloud, boolean planned, String release, String commit,
                                   List<String> approvers, List<String> changeWindows, ArgoCdClient.AppStatus argocd) {
    }

    /** A cluster (the hub Terraform's `env`), the environments in it, and its last approved infrastructure plan. */
    public record ClusterState(String name, String cloud, List<String> environments, boolean infrastructure,
                               Map<String, Object> approvedPlan) {
    }

    /** A release an environment ran, from the history of its release.yaml. */
    public record HistoryEntry(String release, String commit, String gitCommit, String message, String author, Instant at) {
    }

    private final GitHubClient github;
    private final ArgoCdClient argocd;

    public BankReader(GitHubClient github, ArgoCdClient argocd) {
        this.github = github;
        this.argocd = argocd;
    }

    public List<EnvironmentState> environments(Bank bank) {
        Object named = yaml(bank, "bank-profile.yaml", bank.branch()).get("bank");
        String profileBank = named == null ? bank.id() : String.valueOf(named);
        List<EnvironmentState> out = new ArrayList<>();
        for (String env : github.folders(bank.repository(), "environments", bank.branch())) {
            if (!EnvironmentRules.ENVIRONMENTS.contains(env)) {
                continue;
            }
            EnvironmentRules rules = rules(bank, env);
            Map<?, ?> rel = optionalYaml(bank, "environments/" + env + "/release.yaml", bank.branch());
            String release = rel == null ? null : String.valueOf(rel.get("release"));
            String commit = rel == null ? null : commitOf(rel);
            ArgoCdClient.AppStatus status = rules.planned() ? null
                    : argocd.status(bank, profileBank + "-" + env + "-sbp-ih").orElse(null);
            out.add(new EnvironmentState(env, rules.cloud(), rules.planned(), release, commit, rules.approvers(),
                    rules.windows().stream().map(ChangeWindow::toString).toList(), status));
        }
        return out;
    }

    public List<ClusterState> clusters(Bank bank) {
        Map<String, List<String>> members = new java.util.TreeMap<>();
        Map<String, String> clouds = new java.util.HashMap<>();
        for (String env : github.folders(bank.repository(), "environments", bank.branch())) {
            Map<?, ?> e = optionalYaml(bank, "environments/" + env + "/env.yaml", bank.branch());
            if (e == null || !EnvironmentRules.ENVIRONMENTS.contains(env)) {
                continue;
            }
            String cluster = clusterOf(env, e);
            members.computeIfAbsent(cluster, k -> new ArrayList<>()).add(env);
            clouds.put(cluster, String.valueOf(e.get("cloud")));
        }
        List<ClusterState> out = new ArrayList<>();
        for (Map.Entry<String, List<String>> m : members.entrySet()) {
            String c = m.getKey();
            boolean infra = github.file(bank.repository(), "infra/" + c + "/infrastructure.yaml", bank.branch()).isPresent();
            Map<String, Object> plan = github.file(bank.repository(), "infra/" + c + "/plan.json", bank.branch())
                    .map(BankReader::planSummary).orElse(null);
            out.add(new ClusterState(c, clouds.get(c), m.getValue(), infra, plan));
        }
        return out;
    }

    /** The gates of every environment in a cluster (planned ones too), for its infrastructure plans. */
    public List<EnvironmentRules> infraRules(Bank bank, String cluster) {
        List<EnvironmentRules> out = new ArrayList<>();
        for (String env : github.folders(bank.repository(), "environments", bank.branch())) {
            Map<?, ?> e = optionalYaml(bank, "environments/" + env + "/env.yaml", bank.branch());
            if (e != null && EnvironmentRules.ENVIRONMENTS.contains(env) && clusterOf(env, e).equals(cluster)) {
                out.add(rules(bank, env));
            }
        }
        if (out.isEmpty()) {
            throw new ApiException(HttpStatus.NOT_FOUND, bank.id() + " has no environment in cluster " + cluster);
        }
        return out;
    }

    private static String clusterOf(String env, Map<?, ?> e) {
        Object c = e.get("cluster");
        return c == null ? env : String.valueOf(c);
    }

    /** The approved plan's counts and fingerprint (plan.json holds no values). */
    private static Map<String, Object> planSummary(String json) {
        Map<String, Object> s = com.sutherland.sbp.ds.core.Json.object(json);
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("counts", s.get("counts"));
        out.put("fingerprint", s.get("fingerprint"));
        out.put("protected", s.get("protected"));
        return out;
    }

    public EnvironmentRules rules(Bank bank, String env) {
        if (!EnvironmentRules.ENVIRONMENTS.contains(env)) {
            throw new ApiException(HttpStatus.NOT_FOUND, "environment must be one of " + EnvironmentRules.ENVIRONMENTS);
        }
        Map<?, ?> e = optionalYaml(bank, "environments/" + env + "/env.yaml", bank.branch());
        if (e == null) {
            throw new ApiException(HttpStatus.NOT_FOUND, bank.id() + " has no environment " + env);
        }
        try {
            return EnvironmentRules.from(env, e);
        } catch (IllegalArgumentException ex) {
            throw new ApiException(HttpStatus.CONFLICT, "environments/" + env + "/env.yaml: " + ex.getMessage());
        }
    }

    /** Releases the environment ran, newest first, from Git history (each one can be rolled back to). */
    public List<HistoryEntry> history(Bank bank, String env, int limit) {
        rules(bank, env);
        String path = "environments/" + env + "/release.yaml";
        List<HistoryEntry> out = new ArrayList<>();
        for (GitHubClient.FileCommit c : github.history(bank.repository(), path, bank.branch(), limit)) {
            Map<?, ?> rel = optionalYaml(bank, path, c.sha());
            if (rel != null && rel.get("release") != null) {
                out.add(new HistoryEntry(String.valueOf(rel.get("release")), commitOf(rel), c.sha(), c.message(), c.author(), c.at()));
            }
        }
        return out;
    }

    private static String commitOf(Map<?, ?> rel) {
        if (rel.get("products") instanceof Map<?, ?> p && p.get("sbp-ih") instanceof Map<?, ?> ih && ih.get("commit") != null) {
            return String.valueOf(ih.get("commit"));
        }
        return null;
    }

    private Map<?, ?> yaml(Bank bank, String path, String ref) {
        Map<?, ?> m = optionalYaml(bank, path, ref);
        if (m == null) {
            throw new ApiException(HttpStatus.CONFLICT, bank.repository() + " has no " + path);
        }
        return m;
    }

    private Map<?, ?> optionalYaml(Bank bank, String path, String ref) {
        return github.file(bank.repository(), path, ref).map(text -> {
            Object v = new Yaml(new SafeConstructor(new LoaderOptions())).load(text);
            if (!(v instanceof Map<?, ?> m)) {
                throw new ApiException(HttpStatus.CONFLICT, path + ": expected a mapping");
            }
            return m;
        }).orElse(null);
    }
}
