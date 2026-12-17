-- 在 schema.sql 建表后执行。
CREATE OR REPLACE FUNCTION refresh_movie_rating()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    target_movie_id_old INTEGER := NULL; --初始化变量，防止报错
    target_movie_id_new INTEGER := NULL;
BEGIN
    -- 获取受影响的电影 ID
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        target_movie_id_old := OLD.movie_id;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        target_movie_id_new := NEW.movie_id;
    END IF;

    -- 同时重算新旧两部电影（如果是在修改评论，且修改了 movie_id 的情况）
    UPDATE movies AS m
    SET (avg_rating, rating_count) = (
        SELECT COALESCE(ROUND(AVG(r.rating), 2), 0.00), COUNT(r.rating)
        FROM reviews AS r
        WHERE r.movie_id = m.id
    )
    WHERE m.id IN (target_movie_id_old, target_movie_id_new);

    -- 将 RETURN NULL 改为明确的 RETURN
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    ELSE
        RETURN NEW;
    END IF;
END;
$$;

DROP TRIGGER IF EXISTS trg_refresh_movie_rating ON reviews;
CREATE TRIGGER trg_refresh_movie_rating
AFTER INSERT OR UPDATE OR DELETE ON reviews
FOR EACH ROW
EXECUTE FUNCTION refresh_movie_rating();
