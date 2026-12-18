package com.sutherland.sbp.ds.controlplane.web;

import com.sutherland.sbp.ds.controlplane.SbpDsProperties;
import com.sutherland.sbp.ds.controlplane.release.BankReader;
import com.sutherland.sbp.ds.controlplane.release.ReleaseService;
import com.sutherland.sbp.ds.controlplane.release.ReleaseService.PullView;
import com.sutherland.sbp.ds.controlplane.release.ReleaseService.ReleaseRequest;
import com.sutherland.sbp.ds.controlplane.release.ReleaseService.Requested;
import com.sutherland.sbp.ds.controlplane.store.Store;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** The control plane's API, used by the CLI and the web console. */
@RestController
@RequestMapping("/api")
public class ApiController {

    public record Me(String name, List<String> roles) {
    }

    public record BankSummary(String id, String repository, String branch, boolean argocd) {
    }

    public record Note(String comment, String reason) {
    }

    private final SbpDsProperties properties;
    private final BankReader reader;
    private final ReleaseService releases;
    private final Store store;

    public ApiController(SbpDsProperties properties, BankReader reader, ReleaseService releases, Store store) {
        this.properties = properties;
        this.reader = reader;
        this.releases = releases;
        this.store = store;
    }

    @GetMapping("/me")
    public Me me(Authentication auth) {
        return new Me(auth.getName(), auth.getAuthorities().stream().map(GrantedAuthority::getAuthority).sorted().toList());
    }

    @GetMapping("/banks")
    public List<BankSummary> banks() {
        return properties.banks().stream()
                .map(b -> new BankSummary(b.id(), b.repository(), b.branch(), b.argocd() != null && b.argocd().url() != null))
                .toList();
    }

    @GetMapping("/banks/{bank}/environments")
    public List<BankReader.EnvironmentState> environments(@PathVariable String bank) {
        return reader.environments(properties.bank(bank));
    }

    @GetMapping("/banks/{bank}/environments/{env}/history")
    public List<BankReader.HistoryEntry> history(@PathVariable String bank, @PathVariable String env,
                                                 @RequestParam(defaultValue = "20") int limit) {
        return reader.history(properties.bank(bank), env, Math.max(1, Math.min(limit, 50)));
    }

    @PostMapping("/banks/{bank}/environments/{env}/releases")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public Requested release(@PathVariable String bank, @PathVariable String env, @RequestBody ReleaseRequest body,
                             Authentication auth) {
        return releases.request(bank, env, body, auth.getName());
    }

    @GetMapping("/banks/{bank}/clusters")
    public List<BankReader.ClusterState> clusters(@PathVariable String bank) {
        return reader.clusters(properties.bank(bank));
    }

    @PostMapping("/banks/{bank}/clusters/{cluster}/infra-plans")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public Requested infraPlan(@PathVariable String bank, @PathVariable String cluster, Authentication auth) {
        if (!cluster.matches("[a-z0-9][a-z0-9-]{0,30}")) {
            throw new IllegalArgumentException("cluster must be lower-case letters, digits and hyphens");
        }
        return releases.requestInfraPlan(bank, cluster, auth.getName());
    }

    @GetMapping("/banks/{bank}/pulls")
    public List<PullView> pulls(@PathVariable String bank) {
        return releases.pending(bank);
    }

    @PostMapping("/banks/{bank}/pulls/{number}/approve")
    public PullView approve(@PathVariable String bank, @PathVariable int number, @RequestBody(required = false) Note body,
                            Authentication auth) {
        return releases.approve(bank, number, auth.getName(), body == null ? null : body.comment());
    }

    @PostMapping("/banks/{bank}/pulls/{number}/reject")
    public PullView reject(@PathVariable String bank, @PathVariable int number, @RequestBody Note body, Authentication auth) {
        return releases.reject(bank, number, auth.getName(), body.reason());
    }

    @PostMapping("/banks/{bank}/pulls/{number}/merge")
    public PullView merge(@PathVariable String bank, @PathVariable int number, Authentication auth) {
        return releases.merge(bank, number, auth.getName());
    }

    @GetMapping("/banks/{bank}/audit")
    public List<Store.Event> audit(@PathVariable String bank, @RequestParam(defaultValue = "100") int limit) {
        properties.bank(bank);
        return store.events(bank, Math.max(1, Math.min(limit, 1000)));
    }
}
