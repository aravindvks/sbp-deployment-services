package com.sutherland.sbp.ds.controlplane.github;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/** What the control plane does on GitHub: read the environments repository, run the release workflow, merge. */
public interface GitHubClient {

    /** A file's text at a branch or commit; empty if it does not exist. */
    Optional<String> file(String repository, String path, String ref);

    /** The names of the folders directly under a path. */
    List<String> folders(String repository, String path, String ref);

    /** Runs a workflow_dispatch workflow on a branch. */
    void dispatch(String repository, String workflow, String ref, Map<String, String> inputs);

    List<PullRequest> openPulls(String repository);

    PullRequest pull(String repository, int number);

    /** Merges only if the head is still this commit (approvals were given for it). */
    void merge(String repository, int number, String headSha, String title);

    void close(String repository, int number);

    void comment(String repository, int number, String body);

    /** The commits that changed a file, newest first. */
    List<FileCommit> history(String repository, String path, String ref, int limit);

    record PullRequest(int number, String title, String body, String headRef, String headSha, String url, String state,
                       boolean merged, List<String> labels, Instant createdAt) {
        public PullRequest {
            labels = labels == null ? List.of() : List.copyOf(labels);
        }
    }

    record FileCommit(String sha, String message, String author, Instant at) {
    }
}
