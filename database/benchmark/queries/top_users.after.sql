SELECT user_id AS id, message_count AS cnt
FROM mv_top_users
ORDER BY message_count DESC, user_id
LIMIT :top_n;
