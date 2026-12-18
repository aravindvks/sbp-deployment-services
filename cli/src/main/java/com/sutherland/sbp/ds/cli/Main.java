package com.sutherland.sbp.ds.cli;

import com.sutherland.sbp.ds.core.Json;
import com.sutherland.sbp.ds.core.Versions;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

/**
 * sbp-ds: release, promote, roll back, approve and audit through the SBP-DS control plane.
 * Everything goes through the control plane, which enforces the gates; the CLI never touches Git, a registry or a cluster.
 */
public final class Main {

    static final String USAGE = """
            sbp-ds: SBP Deployment Services

              sbp-ds login [--url URL] [--issuer URL] [--client-id ID]   sign in (device flow); saves the settings
              sbp-ds whoami
              sbp-ds banks
              sbp-ds status <bank>                                    what each environment runs, and Argo CD's view
              sbp-ds history <bank> <env>                             releases the environment ran (roll back to any)
              sbp-ds release <bank> <env> --release V --commit SHA    build what is missing, open the release pull request
              sbp-ds promote <bank> <from-env> <to-env>               the release <from-env> runs, to <to-env>
              sbp-ds rollback <bank> <env> --to V                     an earlier release (from history)
              sbp-ds clusters <bank>                                  clusters, their environments and last approved plan
              sbp-ds plan-infra <bank> <cluster>                      run the Terraform runner's plan; opens a pull request
              sbp-ds pending <bank>                                   release and infrastructure pull requests, and what each needs
              sbp-ds approve <bank> <pr> [--comment TEXT]             approve; merges (deploys) when the gates allow
              sbp-ds reject <bank> <pr> --reason TEXT
              sbp-ds merge <bank> <pr>                                merge an approved release once its window opens
              sbp-ds audit <bank> [--limit N]

            Options: --json (print the control plane's answer as JSON), --url URL, --token TOKEN.
            Settings: SBP_DS_URL, SBP_DS_TOKEN, or those saved by 'sbp-ds login' in $SBP_DS_HOME (default ~/.config/sbp-ds).
            """;

    private final PrintStream out;
    private final PrintStream err;
    private final Map<String, String> env;
    private final DeviceLogin.Sleeper sleeper;

    Main(PrintStream out, PrintStream err, Map<String, String> env, DeviceLogin.Sleeper sleeper) {
        this.out = out;
        this.err = err;
        this.env = env;
        this.sleeper = sleeper;
    }

    public static void main(String[] args) {
        System.exit(new Main(System.out, System.err, System.getenv(), s -> Thread.sleep(s * 1000)).run(args));
    }

    /** The exit code: 0 done, 1 refused or failed, 2 wrong usage. */
    int run(String[] argv) {
        Args a;
        try {
            a = Args.parse(argv);
        } catch (IllegalArgumentException e) {
            err.println("sbp-ds: " + e.getMessage());
            return 2;
        }
        if (a.positional.isEmpty() || a.flag("help")) {
            out.print(USAGE);
            return a.positional.isEmpty() && !a.flag("help") ? 2 : 0;
        }
        try {
            return command(a);
        } catch (Api.Refused e) {
            err.println("sbp-ds: " + e.getMessage());
            return 1;
        } catch (IllegalArgumentException e) {
            err.println("sbp-ds: " + e.getMessage());
            return 2;
        }
    }

    private int command(Args a) {
        String cmd = a.positional.get(0);
        if (cmd.equals("login")) {
            return login(a);
        }
        Api api = api(a);
        Object result;
        switch (cmd) {
            case "whoami" -> result = api.get("/api/me");
            case "banks" -> result = api.get("/api/banks");
            case "status" -> result = api.get(bank(a, 2) + "/environments");
            case "history" -> result = api.get(bank(a, 3) + "/environments/" + Api.seg(a.arg(2, "env")) + "/history");
            case "release" -> {
                String release = a.required("release");
                String commit = a.required("commit");
                Versions.requireRelease(release);
                Versions.requireCommit(commit);
                result = api.post(bank(a, 3) + "/environments/" + Api.seg(a.arg(2, "env")) + "/releases",
                        Map.of("release", release, "commit", commit));
            }
            case "promote" -> result = api.post(bank(a, 4) + "/environments/" + Api.seg(a.arg(3, "to-env")) + "/releases",
                    Map.of("fromEnvironment", a.arg(2, "from-env")));
            case "rollback" -> {
                String to = a.required("to");
                Versions.requireRelease(to);
                result = api.post(bank(a, 3) + "/environments/" + Api.seg(a.arg(2, "env")) + "/releases", Map.of("rollbackTo", to));
            }
            case "pending" -> result = api.get(bank(a, 2) + "/pulls");
            case "clusters" -> result = api.get(bank(a, 2) + "/clusters");
            case "plan-infra" -> result = api.post(bank(a, 3) + "/clusters/" + Api.seg(a.arg(2, "cluster")) + "/infra-plans", Map.of());
            case "approve" -> {
                Map<String, Object> body = new LinkedHashMap<>();
                if (a.option("comment") != null) {
                    body.put("comment", a.option("comment"));
                }
                result = api.post(bank(a, 3) + "/pulls/" + pr(a) + "/approve", body);
            }
            case "reject" -> result = api.post(bank(a, 3) + "/pulls/" + pr(a) + "/reject", Map.of("reason", a.required("reason")));
            case "merge" -> result = api.post(bank(a, 3) + "/pulls/" + pr(a) + "/merge", Map.of());
            case "audit" -> result = api.get(bank(a, 2) + "/audit?limit=" + Integer.parseInt(a.optionOr("limit", "50")));
            default -> throw new IllegalArgumentException("unknown command '" + cmd + "' (sbp-ds --help)");
        }
        if (a.flag("json")) {
            out.println(Json.write(result));
        } else {
            Print.result(out, cmd, result);
        }
        return 0;
    }

    private int login(Args a) {
        Properties saved = settings();
        String url = a.optionOr("url", saved.getProperty("url", env.getOrDefault("SBP_DS_URL", "")));
        String issuer = a.optionOr("issuer", saved.getProperty("issuer", ""));
        String client = a.optionOr("client-id", saved.getProperty("client_id", "sbp-ds-cli"));
        if (url.isBlank() || issuer.isBlank()) {
            throw new IllegalArgumentException("first sign-in needs --url (the control plane) and --issuer (the identity provider)");
        }
        String token = new DeviceLogin(sleeper).login(issuer, client, a.optionOr("scope", "openid"), out);
        saved.setProperty("url", url);
        saved.setProperty("issuer", issuer);
        saved.setProperty("client_id", client);
        Path dir = home();
        try {
            Files.createDirectories(dir);
            try (var w = Files.newBufferedWriter(dir.resolve("config"))) {
                saved.store(w, "sbp-ds settings (no secrets)");
            }
            Path t = dir.resolve("token");
            Files.writeString(t, token);
            try {
                Files.setPosixFilePermissions(t, PosixFilePermissions.fromString("rw-------"));
            } catch (UnsupportedOperationException ignored) {
                // not a POSIX file system: the user's profile folder protects it
            }
        } catch (IOException e) {
            throw new Api.Refused(0, "cannot save the sign-in in " + dir + ": " + e.getMessage());
        }
        Object me = new Api(url, token).get("/api/me");
        out.println("Signed in to " + url + " as " + ((Map<?, ?>) me).get("name") + " " + ((Map<?, ?>) me).get("roles"));
        return 0;
    }

    private Api api(Args a) {
        Properties saved = settings();
        String url = a.optionOr("url", env.getOrDefault("SBP_DS_URL", saved.getProperty("url", "")));
        if (url.isBlank()) {
            throw new IllegalArgumentException("no control plane: set SBP_DS_URL or run 'sbp-ds login --url URL --issuer URL'");
        }
        String token = a.option("token");
        if (token == null) {
            token = env.get("SBP_DS_TOKEN");
        }
        if (token == null) {
            try {
                Path t = home().resolve("token");
                token = Files.exists(t) ? Files.readString(t).trim() : null;
            } catch (IOException e) {
                token = null;
            }
        }
        return new Api(url, token);
    }

    private Properties settings() {
        Properties p = new Properties();
        Path f = home().resolve("config");
        if (Files.exists(f)) {
            try (var r = Files.newBufferedReader(f)) {
                p.load(r);
            } catch (IOException e) {
                throw new Api.Refused(0, "cannot read " + f + ": " + e.getMessage());
            }
        }
        return p;
    }

    private Path home() {
        String h = env.get("SBP_DS_HOME");
        return h != null && !h.isBlank() ? Path.of(h) : Path.of(System.getProperty("user.home"), ".config", "sbp-ds");
    }

    private static String bank(Args a, int arity) {
        if (a.positional.size() != arity) {
            throw new IllegalArgumentException("wrong arguments for '" + a.positional.get(0) + "' (sbp-ds --help)");
        }
        return "/api/banks/" + Api.seg(a.arg(1, "bank"));
    }

    private static int pr(Args a) {
        String n = a.arg(2, "pr").replaceFirst("^#", "");
        if (!n.matches("[1-9][0-9]{0,8}")) {
            throw new IllegalArgumentException("pr must be a pull request number");
        }
        return Integer.parseInt(n);
    }

    /** Positional arguments, --name value options and --flags. */
    static final class Args {
        final List<String> positional = new ArrayList<>();
        final Map<String, String> options = new LinkedHashMap<>();
        static final List<String> FLAGS = List.of("json", "help");

        static Args parse(String[] argv) {
            Args a = new Args();
            for (int i = 0; i < argv.length; i++) {
                String s = argv[i];
                if (s.equals("-h")) {
                    a.options.put("help", "true");
                } else if (s.startsWith("--")) {
                    String name = s.substring(2);
                    String value = null;
                    int eq = name.indexOf('=');
                    if (eq >= 0) {
                        value = name.substring(eq + 1);
                        name = name.substring(0, eq);
                    } else if (FLAGS.contains(name)) {
                        value = "true";
                    } else if (i + 1 < argv.length) {
                        value = argv[++i];
                    } else {
                        throw new IllegalArgumentException("--" + name + " needs a value");
                    }
                    a.options.put(name, value);
                } else {
                    a.positional.add(s);
                }
            }
            return a;
        }

        boolean flag(String n) {
            return "true".equals(options.get(n));
        }

        String option(String n) {
            return options.get(n);
        }

        String optionOr(String n, String fallback) {
            String v = options.get(n);
            return v == null ? fallback : v;
        }

        String required(String n) {
            String v = options.get(n);
            if (v == null || v.isBlank()) {
                throw new IllegalArgumentException("--" + n + " is required");
            }
            return v;
        }

        String arg(int i, String name) {
            if (positional.size() <= i) {
                throw new IllegalArgumentException("missing <" + name + "> (sbp-ds --help)");
            }
            return positional.get(i);
        }
    }
}
