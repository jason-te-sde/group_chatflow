SELECT user_id AS id, COUNT(*) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end
GROUP BY user_id
ORDER BY cnt DESC
LIMIT :top_n;
