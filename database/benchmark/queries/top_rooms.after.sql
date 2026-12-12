SELECT room_id AS id, message_count AS cnt
FROM mv_top_rooms
ORDER BY message_count DESC, room_id
LIMIT :top_n;
