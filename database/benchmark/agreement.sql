-- Answer agreement between the two arms (PROTOCOL.md, section 10).
-- Everything runs in one transaction, so now() is the same in the view refresh
-- and in both arms' queries. The transaction is rolled back at the end.
\pset pager off
\set ON_ERROR_STOP on
BEGIN;
SELECT now() AS agreement_time;

REFRESH MATERIALIZED VIEW mv_top_users;
REFRESH MATERIALIZED VIEW mv_top_rooms;
REFRESH MATERIALIZED VIEW mv_messages_per_minute;

CREATE TEMP TABLE agreement_window ON COMMIT DROP AS
SELECT * FROM (VALUES
  ('1h', now() - interval '1 hour', now()),
  ('24h', now() - interval '24 hours', now())
) AS w(label, w_start, w_end);

\echo '=== messagesPerMinute: before vs after, bucket by bucket'
WITH b AS (
  SELECT w.label, date_trunc('minute', m.created_at) AS bucket, COUNT(*) AS cnt
  FROM agreement_window w
  JOIN messages m ON m.created_at BETWEEN w.w_start AND w.w_end
  GROUP BY w.label, bucket
), a AS (
  SELECT w.label, v.bucket, v.message_count AS cnt
  FROM agreement_window w
  JOIN mv_messages_per_minute v
    ON v.bucket BETWEEN date_trunc('minute', CAST(w.w_start AS timestamptz))
                    AND date_trunc('minute', CAST(w.w_end AS timestamptz))
), diff AS (
  SELECT label, bucket, b.cnt AS before_cnt, a.cnt AS after_cnt
  FROM b FULL JOIN a USING (label, bucket)
  WHERE b.cnt IS DISTINCT FROM a.cnt
)
SELECT w.label,
       (SELECT count(*) FROM b WHERE b.label = w.label) AS before_rows,
       (SELECT count(*) FROM a WHERE a.label = w.label) AS after_rows,
       (SELECT count(*) FROM diff WHERE diff.label = w.label) AS differing_buckets,
       (SELECT string_agg(to_char(bucket, 'YYYY-MM-DD HH24:MI') || ' before=' || coalesce(before_cnt::text, '-')
                          || ' after=' || coalesce(after_cnt::text, '-'), '; ' ORDER BY bucket)
        FROM diff WHERE diff.label = w.label) AS differences
FROM agreement_window w
ORDER BY w.label;

\echo '=== topUsers (24 hours): before vs after top 5'
WITH b AS (
  SELECT user_id AS id, COUNT(*) AS cnt
  FROM messages
  WHERE created_at BETWEEN now() - interval '24 hours' AND now()
  GROUP BY user_id
  ORDER BY cnt DESC
  LIMIT 5
), a AS (
  SELECT user_id AS id, message_count AS cnt
  FROM mv_top_users
  ORDER BY message_count DESC, user_id
  LIMIT 5
)
SELECT (SELECT array_agg(cnt ORDER BY cnt DESC) FROM b) = (SELECT array_agg(cnt ORDER BY cnt DESC) FROM a) AS same_counts,
       (SELECT array_agg(id ORDER BY id) FROM b) = (SELECT array_agg(id ORDER BY id) FROM a) AS same_ids,
       (SELECT string_agg(id || '=' || cnt, ', ' ORDER BY cnt DESC, id) FROM b) AS before_top5,
       (SELECT string_agg(id || '=' || cnt, ', ' ORDER BY cnt DESC, id) FROM a) AS after_top5;

\echo '=== topUsers (24 hours): ties at the fifth count, and whole view vs whole raw aggregate'
WITH raw AS (
  SELECT user_id, COUNT(*) AS cnt
  FROM messages
  WHERE created_at BETWEEN now() - interval '24 hours' AND now()
  GROUP BY user_id
), fifth AS (
  SELECT cnt FROM raw ORDER BY cnt DESC LIMIT 1 OFFSET 4
)
SELECT (SELECT cnt FROM fifth) AS fifth_count,
       count(*) FILTER (WHERE raw.cnt > (SELECT cnt FROM fifth)) AS users_above_fifth_count,
       count(*) FILTER (WHERE raw.cnt = (SELECT cnt FROM fifth)) AS users_at_fifth_count,
       (SELECT count(*) FROM raw FULL JOIN mv_top_users v USING (user_id)
        WHERE raw.cnt IS DISTINCT FROM v.message_count) AS users_differing_view_vs_raw,
       (SELECT count(*) FROM raw) AS raw_users,
       (SELECT count(*) FROM mv_top_users) AS view_users
FROM raw;

\echo '=== topRooms (24 hours): before vs after top 5, and whole view vs whole raw aggregate'
WITH b AS (
  SELECT room_id AS id, COUNT(*) AS cnt
  FROM messages
  WHERE created_at BETWEEN now() - interval '24 hours' AND now()
  GROUP BY room_id
  ORDER BY cnt DESC
  LIMIT 5
), a AS (
  SELECT room_id AS id, message_count AS cnt
  FROM mv_top_rooms
  ORDER BY message_count DESC, room_id
  LIMIT 5
), raw AS (
  SELECT room_id, COUNT(*) AS cnt
  FROM messages
  WHERE created_at BETWEEN now() - interval '24 hours' AND now()
  GROUP BY room_id
)
SELECT (SELECT array_agg(cnt ORDER BY cnt DESC) FROM b) = (SELECT array_agg(cnt ORDER BY cnt DESC) FROM a) AS same_counts,
       (SELECT array_agg(id ORDER BY id) FROM b) = (SELECT array_agg(id ORDER BY id) FROM a) AS same_ids,
       (SELECT string_agg(id || '=' || cnt, ', ' ORDER BY cnt DESC, id) FROM b) AS before_top5,
       (SELECT string_agg(id || '=' || cnt, ', ' ORDER BY cnt DESC, id) FROM a) AS after_top5,
       (SELECT count(*) FROM raw FULL JOIN mv_top_rooms v USING (room_id)
        WHERE raw.cnt IS DISTINCT FROM v.message_count) AS rooms_differing_view_vs_raw;

ROLLBACK;
