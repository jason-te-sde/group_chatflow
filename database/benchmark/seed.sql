-- Inserts rows :lo .. :hi - 1 of one benchmark dataset (PROTOCOL.md, section 5).
-- psql variables: seed, chunk, lo, hi, total, days, t_ref.
-- The value shapes follow client/.../MessageGenerator.java and ClientConfig.java.
SELECT setseed(mod(:seed * 7919 + :chunk * 104729, 1000000) / 1000000.0);

INSERT INTO messages (
  message_id, room_id, user_id, username, message, message_type,
  server_id, client_ip, created_at, ingested_at
)
SELECT md5(:'seed' || '-' || g.i)::uuid::text,
       g.room::text,
       g.usr::text,
       'user' || g.usr,
       CASE g.msg
         WHEN 0 THEN 'Hello everyone!'
         WHEN 1 THEN 'How are you all doing?'
         WHEN 2 THEN 'Great to be here!'
         ELSE 'Test message number ' || g.msg
       END,
       CASE WHEN g.kind < 1 / 11.0 THEN 'JOIN'
            WHEN g.kind < 2 / 11.0 THEN 'LEAVE'
            ELSE 'TEXT'
       END,
       'server-' || g.srv,
       '10.0.' || g.ip3 || '.' || g.ip4,
       g.created_at,
       g.created_at + g.lag * interval '1 second'
FROM (
  SELECT i,
         1 + floor(random() * 20)::int AS room,
         1 + floor(random() * 100000)::int AS usr,
         floor(random() * 50)::int AS msg,
         random() AS kind,
         1 + floor(random() * 4)::int AS srv,
         floor(random() * 256)::int AS ip3,
         floor(random() * 256)::int AS ip4,
         random() AS lag,
         :'t_ref'::timestamptz - make_interval(days => :days)
           + (i * (:days * 86400.0 / :total)) * interval '1 second' AS created_at
  FROM generate_series(:lo, :hi - 1) AS i
) AS g;
