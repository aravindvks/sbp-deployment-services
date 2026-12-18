package com.sutherland.sbp.ds.controlplane.argocd;

import com.sutherland.sbp.ds.controlplane.SbpDsProperties;
import com.sutherland.sbp.ds.core.Json;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Map;
import java.util.Optional;
import org.springframework.stereotype.Component;

/** Read-only status of an Argo CD Application, when the bank's Argo CD is configured. */
@Component
public class ArgoCdClient {

    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();

    /** Sync and health as Argo CD reports them, or a reason it could not be read. */
    public record AppStatus(String sync, String health, String revision, String error) {
        static AppStatus unavailable(String why) {
            return new AppStatus("Unknown", "Unknown", null, why);
        }
    }

    public Optional<AppStatus> status(SbpDsProperties.Bank bank, String application) {
        SbpDsProperties.ArgoCd argo = bank.argocd();
        if (argo == null || argo.url() == null || argo.url().isBlank()) {
            return Optional.empty();
        }
        try {
            HttpRequest req = HttpRequest.newBuilder(URI.create(argo.url().replaceAll("/+$", "") + "/api/v1/applications/" + application))
                    .timeout(Duration.ofSeconds(10))
                    .header("Authorization", "Bearer " + (argo.token() == null ? "" : argo.token()))
                    .GET().build();
            HttpResponse<String> r = http.send(req, HttpResponse.BodyHandlers.ofString());
            if (r.statusCode() != 200) {
                return Optional.of(AppStatus.unavailable("Argo CD answered " + r.statusCode()));
            }
            Map<?, ?> status = (Map<?, ?>) Json.object(r.body()).get("status");
            Map<?, ?> sync = status == null ? Map.of() : (Map<?, ?>) status.get("sync");
            Map<?, ?> health = status == null ? Map.of() : (Map<?, ?>) status.get("health");
            return Optional.of(new AppStatus(str(sync, "status"), str(health, "status"), str(sync, "revision"), null));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return Optional.of(AppStatus.unavailable("interrupted"));
        } catch (Exception e) {
            return Optional.of(AppStatus.unavailable("Argo CD unreachable: " + e.getMessage()));
        }
    }

    private static String str(Map<?, ?> m, String k) {
        Object v = m == null ? null : m.get(k);
        return v == null ? "Unknown" : String.valueOf(v);
    }
}
