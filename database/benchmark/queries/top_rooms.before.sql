SELECT room_id AS id, COUNT(*) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end
GROUP BY room_id
ORDER BY cnt DESC
LIMIT :top_n;
