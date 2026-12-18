package com.sutherland.sbp.ds.controlplane;

import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.http.HttpStatus;

/**
 * The control plane's settings ({@code sbp-ds.*}). Banks and addresses come from a configuration file mounted next to
 * the application; the two credentials (GitHub, Argo CD) come from environment variables filled by the cluster's
 * secrets operator. Nothing here is a bank's secret.
 */
@ConfigurationProperties("sbp-ds")
public record SbpDsProperties(List<Bank> banks, GitHub github, Identity identity, Console console) {

    public SbpDsProperties {
        banks = banks == null ? List.of() : List.copyOf(banks);
        github = github == null ? new GitHub(null, null) : github;
        identity = identity == null ? new Identity(null, null) : identity;
        console = console == null ? new Console(null, null) : console;
    }

    /** The web console's sign-in: a public client (authorization code with PKCE) at the same identity provider. */
    public record Console(String clientId, String scope) {
        public Console {
            clientId = clientId == null || clientId.isBlank() ? "sbp-ds-console" : clientId;
            scope = scope == null || scope.isBlank() ? "openid profile" : scope;
        }
    }

    /** One bank: its environments repository, and optionally its Argo CD for live status. */
    public record Bank(String id, String repository, String branch, String workflow, String terraformWorkflow, ArgoCd argocd) {
        public Bank {
            if (id == null || !id.matches("[a-z0-9][a-z0-9-]{1,40}")) {
                throw new IllegalArgumentException("sbp-ds.banks[].id must be the bank's short name (bank-profile.yaml bank)");
            }
            if (repository == null || !repository.matches("[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")) {
                throw new IllegalArgumentException("sbp-ds.banks[].repository must be owner/name");
            }
            branch = branch == null || branch.isBlank() ? "main" : branch;
            workflow = workflow == null || workflow.isBlank() ? "release.yml" : workflow;
            terraformWorkflow = terraformWorkflow == null || terraformWorkflow.isBlank() ? "terraform.yml" : terraformWorkflow;
        }
    }

    /** Argo CD's API, read-only: an account token with get on applications. */
    public record ArgoCd(String url, String token) {
    }

    /** GitHub's API and the control plane's token (fine-grained, or a GitHub App's installation token). */
    public record GitHub(String apiUrl, String token) {
        public GitHub {
            apiUrl = apiUrl == null || apiUrl.isBlank() ? "https://api.github.com" : apiUrl.replaceAll("/+$", "");
        }
    }

    /** Which claims of the sign-in token name the user and carry the roles (Keycloak: realm_access.roles). */
    public record Identity(String usernameClaim, String rolesClaim) {
        public Identity {
            usernameClaim = usernameClaim == null || usernameClaim.isBlank() ? "preferred_username" : usernameClaim;
            rolesClaim = rolesClaim == null || rolesClaim.isBlank() ? "roles" : rolesClaim;
        }
    }

    public Bank bank(String id) {
        return banks.stream().filter(b -> b.id().equals(id)).findFirst()
                .orElseThrow(() -> new ApiException(HttpStatus.NOT_FOUND, "no bank '" + id + "' in this control plane"));
    }
}
