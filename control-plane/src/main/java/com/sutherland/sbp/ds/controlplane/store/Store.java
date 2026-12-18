package com.sutherland.sbp.ds.controlplane.store;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/**
 * The control plane's records in PostgreSQL: release requests, approvals, and the audit trail. The audit trail is
 * only ever appended to; nothing here updates or deletes it.
 */
@Repository
public class Store {

    public enum Action { REQUESTED, APPROVED, APPROVAL_REFUSED, REJECTED, MERGED, MERGE_FAILED }

    /** A request for a release (environment set) or an infrastructure plan (cluster set). */
    public record Request(UUID id, String bank, String environment, String cluster, String kind, String release, String commit,
                          String fromEnvironment, String requestedBy, Instant requestedAt) {
    }

    public record Approval(String approver, String comment, Instant at) {
    }

    public record Event(long id, Instant at, String actor, Action action, String bank, String environment, String cluster,
                        Integer pull, String release, String detail) {
    }

    private final JdbcClient jdbc;

    public Store(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void save(Request r) {
        jdbc.sql("""
                insert into release_request (id, bank, environment, cluster, kind, release_version, hub_commit, from_environment,
                                             requested_by, requested_at)
                values (:id, :bank, :environment, :cluster, :kind, :release, :commit, :from, :by, :at)""")
                .param("id", r.id()).param("bank", r.bank()).param("environment", r.environment()).param("cluster", r.cluster())
                .param("kind", r.kind())
                .param("release", r.release()).param("commit", r.commit()).param("from", r.fromEnvironment())
                .param("by", r.requestedBy()).param("at", ts(r.requestedAt()))
                .update();
    }

    public Optional<Request> request(UUID id) {
        return jdbc.sql("select * from release_request where id = :id").param("id", id)
                .query((rs, n) -> new Request(rs.getObject("id", UUID.class), rs.getString("bank"), rs.getString("environment"),
                        rs.getString("cluster"), rs.getString("kind"), rs.getString("release_version"), rs.getString("hub_commit"),
                        rs.getString("from_environment"), rs.getString("requested_by"),
                        rs.getObject("requested_at", OffsetDateTime.class).toInstant()))
                .optional();
    }

    /** Records an approval for this head commit; approving twice is the same as once. */
    public void approve(String bank, int pull, String headSha, String approver, String comment, Instant at) {
        Integer existing = jdbc.sql("""
                select count(*) from approval
                where bank = :bank and pull_number = :pull and head_sha = :sha and approver = :approver""")
                .param("bank", bank).param("pull", pull).param("sha", headSha).param("approver", approver)
                .query(Integer.class).single();
        if (existing != null && existing > 0) {
            return;
        }
        jdbc.sql("""
                insert into approval (bank, pull_number, head_sha, approver, comment, approved_at)
                values (:bank, :pull, :sha, :approver, :comment, :at)""")
                .param("bank", bank).param("pull", pull).param("sha", headSha).param("approver", approver)
                .param("comment", comment).param("at", ts(at))
                .update();
    }

    /** Approvals given for this head commit only. */
    public List<Approval> approvals(String bank, int pull, String headSha) {
        return jdbc.sql("""
                select approver, comment, approved_at from approval
                where bank = :bank and pull_number = :pull and head_sha = :sha order by approved_at""")
                .param("bank", bank).param("pull", pull).param("sha", headSha)
                .query((rs, n) -> new Approval(rs.getString("approver"), rs.getString("comment"),
                        rs.getObject("approved_at", OffsetDateTime.class).toInstant()))
                .list();
    }

    public void audit(Instant at, String actor, Action action, String bank, String environment, String cluster, Integer pull,
                      String release, String detail) {
        jdbc.sql("""
                insert into audit_event (at, actor, action, bank, environment, cluster, pull_number, release_version, detail)
                values (:at, :actor, :action, :bank, :environment, :cluster, :pull, :release, :detail)""")
                .param("at", ts(at)).param("actor", actor).param("action", action.name()).param("bank", bank)
                .param("environment", environment).param("cluster", cluster).param("pull", pull).param("release", release)
                .param("detail", detail == null ? null : detail.length() > 4000 ? detail.substring(0, 4000) : detail)
                .update();
    }

    /** Newest first. */
    public List<Event> events(String bank, int limit) {
        return jdbc.sql("select * from audit_event where bank = :bank order by at desc, id desc limit :limit")
                .param("bank", bank).param("limit", limit)
                .query((rs, n) -> new Event(rs.getLong("id"), rs.getObject("at", OffsetDateTime.class).toInstant(),
                        rs.getString("actor"), Action.valueOf(rs.getString("action")), rs.getString("bank"),
                        rs.getString("environment"), rs.getString("cluster"), rs.getObject("pull_number", Integer.class), rs.getString("release_version"),
                        rs.getString("detail")))
                .list();
    }

    private static OffsetDateTime ts(Instant i) {
        return OffsetDateTime.ofInstant(i, ZoneOffset.UTC);
    }
}
