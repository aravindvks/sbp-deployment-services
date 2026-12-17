package com.sutherland.sbp.ds.controlplane.github;

/** GitHub refused or failed a call. */
public class GitHubException extends RuntimeException {

    private final int status;

    public GitHubException(int status, String message) {
        super(message);
        this.status = status;
    }

    public int status() {
        return status;
    }
}
