SELECT message_id, room_id, user_id, username, message, message_type, server_id, client_ip, created_at
FROM messages
WHERE room_id = :room_id AND created_at BETWEEN :w_start AND :w_end
ORDER BY created_at
LIMIT :limit_n;
SELECT message_id, room_id, user_id, username, message, message_type, server_id, client_ip, created_at
FROM messages
WHERE user_id = :user_id AND created_at BETWEEN :w_start AND :w_end
ORDER BY created_at
LIMIT :limit_n;
SELECT COUNT(DISTINCT user_id) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end;
SELECT room_id, MAX(created_at) AS last_activity
FROM messages
WHERE user_id = :user_id
GROUP BY room_id
ORDER BY last_activity DESC;
SELECT bucket, message_count AS cnt
FROM mv_messages_per_minute
WHERE bucket BETWEEN date_trunc('minute', CAST(:w_start AS timestamptz))
    AND date_trunc('minute', CAST(:w_end AS timestamptz))
ORDER BY bucket;
SELECT date_trunc('second', created_at) AS bucket, COUNT(*) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end
GROUP BY bucket
ORDER BY bucket;
SELECT user_id AS id, COUNT(*) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end
GROUP BY user_id
ORDER BY cnt DESC
LIMIT :top_n;
SELECT room_id AS id, COUNT(*) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end
GROUP BY room_id
ORDER BY cnt DESC
LIMIT :top_n;
SELECT room_id AS id, COUNT(*) AS cnt
FROM messages
WHERE user_id = :user_id AND created_at BETWEEN :w_start AND :w_end
GROUP BY room_id
ORDER BY cnt DESC;
