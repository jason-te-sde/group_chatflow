SELECT date_trunc('minute', created_at) AS bucket, COUNT(*) AS cnt
FROM messages
WHERE created_at BETWEEN :w_start AND :w_end
GROUP BY bucket
ORDER BY bucket;
