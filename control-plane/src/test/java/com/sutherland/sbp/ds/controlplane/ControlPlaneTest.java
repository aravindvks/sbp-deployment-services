package com.sutherland.sbp.ds.controlplane;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.hasSize;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.sutherland.sbp.ds.controlplane.github.GitHubClient;
import com.sutherland.sbp.ds.controlplane.github.GitHubClient.PullRequest;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.http.MediaType;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.RequestPostProcessor;

@SpringBootTest(properties = {
        "SBP_DS_ISSUER_URI=https://issuer.test/realms/sbp",
        "sbp-ds.merge-check-interval=PT24H",
        "sbp-ds.banks[0].id=sample-bank-uk", "sbp-ds.banks[0].repository=sutherland/sbp-env-sample-bank-uk"})
@AutoConfigureMockMvc
@Testcontainers
class ControlPlaneTest {

    /** The same database as production: PostgreSQL 16. */
    @Container
    @ServiceConnection
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:16-alpine");

    static final String REPO = "sutherland/sbp-env-sample-bank-uk";
    /** Tuesday 15 December 2026, 23:00 in London (inside prod's window). */
    static final AtomicReference<Instant> NOW = new AtomicReference<>(Instant.parse("2026-12-15T23:00:00Z"));

    @TestConfiguration
    static class TestClock {
        @Bean
        @Primary
        Clock testClock() {
            return new Clock() {
                @Override
                public java.time.ZoneId getZone() {
                    return ZoneOffset.UTC;
                }

                @Override
                public Clock withZone(java.time.ZoneId zone) {
                    return this;
                }

                @Override
                public Instant instant() {
                    return NOW.get();
                }
            };
        }
    }

    @Autowired
    MockMvc mvc;
    @Autowired
    JdbcClient jdbc;
    @MockBean
    GitHubClient github;
    @MockBean
    JwtDecoder jwtDecoder;

    static final String PROFILE = "apiVersion: sbp.sutherland/v1\nkind: BankProfile\nbank: sample-bank-uk\n";
    static final String DEV = "environment: dev\ncloud: oci\n";
    static final String DEMO = "environment: demo\ncloud: oci\n";
    static final String PROD = """
            environment: prod
            cloud: oci
            approvers: [bank-change-manager, sutherland-delivery-lead]
            changeWindows:
              - days: [tue, wed, thu]
                from: "22:00"
                to: "02:00"
                timezone: Europe/London
            """;
    static final String RELEASE = "release: \"2026.12.1\"\nproducts:\n  sbp-ih:\n    commit: 79c4b1908434\n";

    @BeforeEach
    void repository() {
        for (String table : List.of("approval", "release_request", "audit_event")) {
            jdbc.sql("delete from " + table).update();      // each test starts empty (test only: the audit trail is append-only)
        }
        NOW.set(Instant.parse("2026-12-15T23:00:00Z"));
        when(github.file(eq(REPO), anyString(), anyString())).thenReturn(Optional.empty());
        file("bank-profile.yaml", PROFILE);
        file("environments/dev/env.yaml", DEV);
        file("environments/demo/env.yaml", DEMO);
        file("environments/prod/env.yaml", PROD);
        file("environments/dev/release.yaml", RELEASE);
        when(github.folders(REPO, "environments", "main")).thenReturn(List.of("demo", "dev", "prod"));
    }

    void file(String path, String text) {
        when(github.file(REPO, path, "main")).thenReturn(Optional.of(text));
    }

    static RequestPostProcessor user(String name, String... roles) {
        return jwt().jwt(j -> j.subject(name).claim("preferred_username", name).claim("roles", List.of(roles)))
                .authorities(java.util.Arrays.stream(roles).map(SimpleGrantedAuthority::new)
                        .toArray(org.springframework.security.core.GrantedAuthority[]::new));
    }

    /** Asks for a release as this user and returns the request ID the workflow was given. */
    String requestRelease(String env, String user) throws Exception {
        mvc.perform(post("/api/banks/sample-bank-uk/environments/" + env + "/releases").with(user(user, "sbp-ds-releaser"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"release\":\"2026.12.2\",\"commit\":\"abcdef123456\"}"))
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.kind").value("release"));
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, String>> inputs = ArgumentCaptor.forClass(Map.class);
        verify(github, org.mockito.Mockito.atLeastOnce()).dispatch(eq(REPO), eq("release.yml"), eq("main"), inputs.capture());
        Map<String, String> in = inputs.getValue();
        org.junit.jupiter.api.Assertions.assertEquals(user, in.get("requested_by"));
        org.junit.jupiter.api.Assertions.assertEquals(env, in.get("environment"));
        return in.get("request_id");
    }

    /** The release pull request the workflow would open for that request. */
    void openPull(int number, String env, String requestId) {
        String body = "Release 2026.12.2 to " + env + " (hub commit `abcdef123456`).\n\n- Requested by: someone\n"
                + (requestId == null ? "" : "- SBP-DS request: " + requestId + "\n");
        PullRequest pr = new PullRequest(number, "Release 2026.12.2 to " + env, body, "sbp-release/" + env + "/2026.12.2-99",
                "headsha" + number, "https://github.com/" + REPO + "/pull/" + number, "open", false, List.of("sbp-release"),
                Instant.parse("2026-12-15T22:00:00Z"));
        when(github.pull(REPO, number)).thenReturn(pr);
        when(github.openPulls(REPO)).thenReturn(List.of(pr));
    }

    @Test
    void signInRequired() throws Exception {
        mvc.perform(get("/api/banks")).andExpect(status().isUnauthorized());
        mvc.perform(get("/actuator/health")).andExpect(status().isOk());
    }

    @Test
    void viewerSeesEnvironmentsButCannotRelease() throws Exception {
        mvc.perform(get("/api/banks/sample-bank-uk/environments").with(user("vera", "sbp-ds-viewer")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$", hasSize(3)))
                .andExpect(jsonPath("$[1].name").value("dev"))
                .andExpect(jsonPath("$[1].release").value("2026.12.1"))
                .andExpect(jsonPath("$[2].approvers", hasSize(2)));
        mvc.perform(post("/api/banks/sample-bank-uk/environments/dev/releases").with(user("vera", "sbp-ds-viewer"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"release\":\"2026.12.2\",\"commit\":\"abcdef1\"}"))
                .andExpect(status().isForbidden());
        verify(github, never()).dispatch(anyString(), anyString(), anyString(), any());
    }

    @Test
    void badRequestsRefused() throws Exception {
        mvc.perform(post("/api/banks/sample-bank-uk/environments/dev/releases").with(user("asha", "sbp-ds-releaser"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"release\":\"2026.12.02\",\"commit\":\"abcdef1\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail", containsString("no leading zeros")));
        mvc.perform(get("/api/banks/other-bank/environments").with(user("vera", "sbp-ds-viewer")))
                .andExpect(status().isNotFound());
    }

    @Test
    void plannedEnvironmentRefused() throws Exception {
        file("environments/prod/env.yaml", "environment: prod\ncloud: oci\nplanned: true\n");
        mvc.perform(post("/api/banks/sample-bank-uk/environments/prod/releases").with(user("asha", "sbp-ds-releaser"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"release\":\"2026.12.2\",\"commit\":\"abcdef1\"}"))
                .andExpect(status().isConflict());
    }

    @Test
    void demoFourEyesThenMerge() throws Exception {
        String id = requestRelease("demo", "asha");
        openPull(12, "demo", id);
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/12/approve").with(user("asha", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.detail", containsString("four eyes")));
        verify(github, never()).merge(anyString(), anyInt(), anyString(), anyString());

        mvc.perform(post("/api/banks/sample-bank-uk/pulls/12/approve").with(user("ravi", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"comment\":\"checked the smoke test\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.merged").value(true))
                .andExpect(jsonPath("$.requester").value("asha"));
        verify(github).merge(REPO, 12, "headsha12", "Release 2026.12.2 to demo");

        mvc.perform(get("/api/banks/sample-bank-uk/audit").with(user("vera", "sbp-ds-viewer")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].action").value("MERGED"))
                .andExpect(jsonPath("$[1].action").value("APPROVED"))
                .andExpect(jsonPath("$[2].action").value("APPROVAL_REFUSED"))
                .andExpect(jsonPath("$[3].action").value("REQUESTED"));
    }

    @Test
    void prodWaitsForItsWindowThenTheCheckMerges() throws Exception {
        NOW.set(Instant.parse("2026-12-16T09:00:00Z"));     // Wednesday morning: outside the window
        String id = requestRelease("prod", "bank-change-manager");
        openPull(20, "prod", id);
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/20/approve").with(user("ravi", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.detail", containsString("not a named approver")));
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/20/approve").with(user("sutherland-delivery-lead", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.merged").value(false))
                .andExpect(jsonPath("$.waitingForWindow").value(true));
        verify(github, never()).merge(anyString(), anyInt(), anyString(), anyString());

        NOW.set(Instant.parse("2026-12-16T22:30:00Z"));     // Wednesday 22:30 in London: the window is open
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/20/merge").with(user("sutherland-delivery-lead", "sbp-ds-approver")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.merged").value(true));
        verify(github).merge(REPO, 20, "headsha20", "Release 2026.12.2 to prod");
    }

    @Test
    void pullNotRequestedThroughSbpDsCannotBeApproved() throws Exception {
        openPull(30, "dev", null);
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/30/approve").with(user("ravi", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.detail", containsString("not requested through SBP-DS")));
        mvc.perform(get("/api/banks/sample-bank-uk/pulls").with(user("vera", "sbp-ds-viewer")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].requestedThroughSbpDs").value(false))
                .andExpect(jsonPath("$[0].mergeable").value(false));
    }

    @Test
    void newCommitOnTheBranchNeedsANewApproval() throws Exception {
        String id = requestRelease("demo", "asha");
        openPull(40, "demo", id);
        NOW.set(Instant.parse("2026-12-15T23:00:00Z"));
        // Approve, but make GitHub refuse the merge (head moved): nothing is merged and the failure is audited.
        org.mockito.Mockito.doThrow(new com.sutherland.sbp.ds.controlplane.github.GitHubException(409, "Head branch was modified"))
                .when(github).merge(REPO, 40, "headsha40", "Release 2026.12.2 to demo");
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/40/approve").with(user("ravi", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isBadGateway());
        PullRequest moved = new PullRequest(40, "Release 2026.12.2 to demo",
                "Release 2026.12.2 to demo (hub commit `abcdef123456`).\n\n- SBP-DS request: " + id + "\n",
                "sbp-release/demo/2026.12.2-99", "newsha", "u", "open", false, List.of(), Instant.parse("2026-12-15T22:00:00Z"));
        when(github.openPulls(REPO)).thenReturn(List.of(moved));
        mvc.perform(get("/api/banks/sample-bank-uk/pulls").with(user("vera", "sbp-ds-viewer")))
                .andExpect(jsonPath("$[0].approvals", hasSize(0)))
                .andExpect(jsonPath("$[0].mergeable").value(false));
    }

    @Test
    void rejectClosesThePullRequest() throws Exception {
        String id = requestRelease("dev", "asha");
        openPull(50, "dev", id);
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/50/reject").with(user("ravi", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"reason\":\"wrong commit\"}"))
                .andExpect(status().isOk());
        verify(github).close(REPO, 50);
    }

    @Test
    void rollbackFindsTheCommitInHistory() throws Exception {
        when(github.history(REPO, "environments/dev/release.yaml", "main", 50)).thenReturn(List.of(
                new GitHubClient.FileCommit("c2", "Release 2026.12.1 to dev", "sbp-ds release", Instant.parse("2026-12-10T10:00:00Z")),
                new GitHubClient.FileCommit("c1", "Release 2026.11.4 to dev", "sbp-ds release", Instant.parse("2026-11-20T10:00:00Z"))));
        when(github.file(REPO, "environments/dev/release.yaml", "c2")).thenReturn(Optional.of(RELEASE));
        when(github.file(REPO, "environments/dev/release.yaml", "c1"))
                .thenReturn(Optional.of("release: \"2026.11.4\"\nproducts:\n  sbp-ih:\n    commit: 1111111aaaaa\n"));
        mvc.perform(post("/api/banks/sample-bank-uk/environments/dev/releases").with(user("asha", "sbp-ds-releaser"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"rollbackTo\":\"2026.11.4\"}"))
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.kind").value("rollback"))
                .andExpect(jsonPath("$.commit").value("1111111aaaaa"));
    }

    /** The infrastructure plan's pull request the Terraform workflow would open. */
    void openInfraPull(int number, String cluster, String requestId, int protectedDestroys) {
        String body = "Terraform plan for cluster **" + cluster + "**: 1 to add.\n\n- Requested by: someone\n- Deletes or replaces: "
                + protectedDestroys + "\n- Protected deletes or replaces: " + protectedDestroys + "\n"
                + (requestId == null ? "" : "- SBP-DS request: " + requestId + "\n");
        PullRequest pr = new PullRequest(number, "Infrastructure plan for " + cluster, body, "sbp-infra/" + cluster + "/77",
                "infrasha" + number, "https://github.com/" + REPO + "/pull/" + number, "open", false, List.of(),
                Instant.parse("2026-12-15T22:00:00Z"));
        when(github.pull(REPO, number)).thenReturn(pr);
        when(github.openPulls(REPO)).thenReturn(List.of(pr));
    }

    String requestInfraPlan(String cluster, String user) throws Exception {
        file("infra/" + cluster + "/infrastructure.yaml", "kind: Infrastructure\ncluster: " + cluster + "\n");
        mvc.perform(post("/api/banks/sample-bank-uk/clusters/" + cluster + "/infra-plans").with(user(user, "sbp-ds-releaser")))
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.kind").value("infra-plan"))
                .andExpect(jsonPath("$.cluster").value(cluster));
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, String>> inputs = ArgumentCaptor.forClass(Map.class);
        verify(github, org.mockito.Mockito.atLeastOnce()).dispatch(eq(REPO), eq("terraform.yml"), eq("main"), inputs.capture());
        org.junit.jupiter.api.Assertions.assertEquals(cluster, inputs.getValue().get("cluster"));
        return inputs.getValue().get("request_id");
    }

    @Test
    void infrastructureIsNeverSelfApprovedAndDestroysNeedTwoApprovers() throws Exception {
        String id = requestInfraPlan("dev", "asha");
        openInfraPull(60, "dev", id, 1);
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/60/approve").with(user("asha", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.detail", containsString("own infrastructure plan")));
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/60/approve").with(user("ravi", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.kind").value("infra"))
                .andExpect(jsonPath("$.merged").value(false))
                .andExpect(jsonPath("$.reasons[0]", containsString("needs 1 more approval")));
        verify(github, never()).merge(anyString(), anyInt(), anyString(), anyString());
        mvc.perform(post("/api/banks/sample-bank-uk/pulls/60/approve").with(user("meera", "sbp-ds-approver"))
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.merged").value(true));
        verify(github).merge(REPO, 60, "infrasha60", "Infrastructure plan for dev");
        mvc.perform(get("/api/banks/sample-bank-uk/audit").with(user("vera", "sbp-ds-viewer")))
                .andExpect(jsonPath("$[0].action").value("MERGED"))
                .andExpect(jsonPath("$[0].cluster").value("dev"));
    }

    @Test
    void infraPlanNeedsAnInfrastructureFileAndAKnownCluster() throws Exception {
        mvc.perform(post("/api/banks/sample-bank-uk/clusters/dev/infra-plans").with(user("asha", "sbp-ds-releaser")))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.detail", containsString("infrastructure.yaml")));
        mvc.perform(post("/api/banks/sample-bank-uk/clusters/nowhere/infra-plans").with(user("asha", "sbp-ds-releaser")))
                .andExpect(status().isNotFound());
        mvc.perform(post("/api/banks/sample-bank-uk/clusters/dev/infra-plans").with(user("vera", "sbp-ds-viewer")))
                .andExpect(status().isForbidden());
    }

    @Test
    void clustersListTheirEnvironmentsAndLastApprovedPlan() throws Exception {
        file("infra/prod/infrastructure.yaml", "kind: Infrastructure\n");
        file("infra/prod/plan.json", "{\"format\":1,\"fingerprint\":\"abc\",\"counts\":{\"add\":3,\"change\":0,\"destroy\":0,\"replace\":0},\"protected\":[]}");
        mvc.perform(get("/api/banks/sample-bank-uk/clusters").with(user("vera", "sbp-ds-viewer")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$", hasSize(3)))
                .andExpect(jsonPath("$[2].name").value("prod"))
                .andExpect(jsonPath("$[2].infrastructure").value(true))
                .andExpect(jsonPath("$[2].approvedPlan.counts.add").value(3));
    }

    @Test
    void consoleSettingsArePublicAndThePageIsLockedDown() throws Exception {
        mvc.perform(get("/console/config"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.issuer").value("https://issuer.test/realms/sbp"))
                .andExpect(jsonPath("$.clientId").value("sbp-ds-console"))
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                        .string("Content-Security-Policy", containsString("connect-src 'self' https://issuer.test")));
    }

    @Test
    void meShowsRoles() throws Exception {
        mvc.perform(get("/api/me").with(user("asha", "sbp-ds-releaser", "sbp-ds-viewer")))
                .andExpect(jsonPath("$.name").value("asha"))
                .andExpect(jsonPath("$.roles", hasSize(2)));
    }
}
