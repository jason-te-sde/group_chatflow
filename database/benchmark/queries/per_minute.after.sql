SELECT bucket, message_count AS cnt
FROM mv_messages_per_minute
WHERE bucket BETWEEN date_trunc('minute', CAST(:w_start AS timestamptz))
    AND date_trunc('minute', CAST(:w_end AS timestamptz))
ORDER BY bucket;
