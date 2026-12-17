package com.sutherland.sbp.ds.controlplane.github;

import com.sutherland.sbp.ds.controlplane.SbpDsProperties;
import com.sutherland.sbp.ds.core.Json;
import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.stereotype.Component;

/** GitHub's REST API over the JDK's HTTP client. */
@Component
public class HttpGitHubClient implements GitHubClient {

    private static final String JSON = "application/vnd.github+json";
    private static final String RAW = "application/vnd.github.raw+json";

    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    private final String api;
    private final String token;

    public HttpGitHubClient(SbpDsProperties properties) {
        this.api = properties.github().apiUrl();
        this.token = properties.github().token();
    }

    @Override
    public Optional<String> file(String repository, String path, String ref) {
        Response r = call("GET", "/repos/" + repository + "/contents/" + path + "?ref=" + enc(ref), null, RAW);
        if (r.status == 404) {
            return Optional.empty();
        }
        return Optional.of(r.ok().body);
    }

    @Override
    public List<String> folders(String repository, String path, String ref) {
        Response r = call("GET", "/repos/" + repository + "/contents/" + path + "?ref=" + enc(ref), null, JSON);
        if (r.status == 404) {
            return List.of();
        }
        List<String> out = new ArrayList<>();
        for (Object o : list(r.ok().body)) {
            Map<?, ?> m = (Map<?, ?>) o;
            if ("dir".equals(m.get("type"))) {
                out.add(String.valueOf(m.get("name")));
            }
        }
        return out;
    }

    @Override
    public void dispatch(String repository, String workflow, String ref, Map<String, String> inputs) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("ref", ref);
        body.put("inputs", inputs);
        call("POST", "/repos/" + repository + "/actions/workflows/" + workflow + "/dispatches", body, JSON).ok();
    }

    @Override
    public List<PullRequest> openPulls(String repository) {
        List<PullRequest> out = new ArrayList<>();
        for (Object o : list(call("GET", "/repos/" + repository + "/pulls?state=open&per_page=100", null, JSON).ok().body)) {
            out.add(pullOf((Map<?, ?>) o));
        }
        return out;
    }

    @Override
    public PullRequest pull(String repository, int number) {
        Response r = call("GET", "/repos/" + repository + "/pulls/" + number, null, JSON);
        if (r.status == 404) {
            throw new GitHubException(404, "no pull request #" + number + " in " + repository);
        }
        return pullOf(Json.object(r.ok().body));
    }

    @Override
    public void merge(String repository, int number, String headSha, String title) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("sha", headSha);
        body.put("merge_method", "merge");
        body.put("commit_title", title + " (#" + number + ")");
        call("PUT", "/repos/" + repository + "/pulls/" + number + "/merge", body, JSON).ok();
    }

    @Override
    public void close(String repository, int number) {
        call("PATCH", "/repos/" + repository + "/pulls/" + number, Map.of("state", "closed"), JSON).ok();
    }

    @Override
    public void comment(String repository, int number, String body) {
        call("POST", "/repos/" + repository + "/issues/" + number + "/comments", Map.of("body", body), JSON).ok();
    }

    @Override
    public List<FileCommit> history(String repository, String path, String ref, int limit) {
        String q = "/repos/" + repository + "/commits?path=" + enc(path) + "&sha=" + enc(ref) + "&per_page=" + limit;
        List<FileCommit> out = new ArrayList<>();
        for (Object o : list(call("GET", q, null, JSON).ok().body)) {
            Map<?, ?> m = (Map<?, ?>) o;
            Map<?, ?> commit = (Map<?, ?>) m.get("commit");
            Map<?, ?> author = (Map<?, ?>) commit.get("author");
            out.add(new FileCommit(String.valueOf(m.get("sha")), String.valueOf(commit.get("message")).lines().findFirst().orElse(""),
                    String.valueOf(author.get("name")), Instant.parse(String.valueOf(author.get("date")))));
        }
        return out;
    }

    static PullRequest pullOf(Map<?, ?> m) {
        Map<?, ?> head = (Map<?, ?>) m.get("head");
        List<String> labels = new ArrayList<>();
        if (m.get("labels") instanceof List<?> l) {
            for (Object x : l) {
                labels.add(String.valueOf(((Map<?, ?>) x).get("name")));
            }
        }
        boolean merged = Boolean.TRUE.equals(m.get("merged")) || m.get("merged_at") != null;
        return new PullRequest(((Number) m.get("number")).intValue(), String.valueOf(m.get("title")),
                m.get("body") == null ? "" : String.valueOf(m.get("body")), String.valueOf(head.get("ref")),
                String.valueOf(head.get("sha")), String.valueOf(m.get("html_url")), String.valueOf(m.get("state")), merged,
                labels, Instant.parse(String.valueOf(m.get("created_at"))));
    }

    private static List<?> list(String body) {
        Object v = Json.parse(body);
        if (!(v instanceof List<?> l)) {
            throw new GitHubException(502, "GitHub: expected a list");
        }
        return l;
    }

    private static String enc(String s) {
        return URLEncoder.encode(s, StandardCharsets.UTF_8);
    }

    private record Response(int status, String body, String what) {
        Response ok() {
            if (status / 100 != 2) {
                String msg = body;
                try {
                    Object m = Json.object(body).get("message");
                    msg = m == null ? body : String.valueOf(m);
                } catch (RuntimeException ignored) {
                    // not JSON: keep the body
                }
                throw new GitHubException(status, "GitHub " + what + ": " + status + " " + msg);
            }
            return this;
        }
    }

    private Response call(String method, String path, Object body, String accept) {
        if (token == null || token.isBlank()) {
            throw new GitHubException(503, "the control plane has no GitHub token (SBP_DS_GITHUB_TOKEN)");
        }
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create(api + path))
                .timeout(Duration.ofSeconds(30))
                .header("Accept", accept)
                .header("Authorization", "Bearer " + token)
                .header("X-GitHub-Api-Version", "2022-11-28")
                .method(method, body == null ? HttpRequest.BodyPublishers.noBody()
                        : HttpRequest.BodyPublishers.ofString(Json.write(body)));
        if (body != null) {
            b.header("Content-Type", "application/json");
        }
        try {
            HttpResponse<String> r = http.send(b.build(), HttpResponse.BodyHandlers.ofString());
            return new Response(r.statusCode(), r.body(), method + " " + path.replaceAll("\\?.*", ""));
        } catch (IOException e) {
            throw new GitHubException(502, "GitHub unreachable: " + e.getMessage());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new GitHubException(502, "interrupted");
        }
    }
}
