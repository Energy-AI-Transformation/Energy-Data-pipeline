-- 발전소·호기 기준정보 이관: 옛 plants 142행 -> 발전소 66곳, 호기 141기, 수집키 142개.
-- 근거: DB-PRD/021-site-grouping.md(묶음), 021-site-coordinates.csv(좌표), 02-db1-design.md 4장.
--
-- 호출자가 같은 세션, 한 트랜잭션 안에서 먼저 준비한다 (BEGIN/COMMIT 은 여기 없다).
-- 관리자 계정, ON_ERROR_STOP=1 로 실행한다. 이미 적재된 DB 에서는 멈춘다.
--   pg_temp.old_plants   옛 public.plants 와 같은 컬럼
--   pg_temp.old_quality  옛 research.plants 와 같은 컬럼
--   pg_temp.site_coords  좌표 CSV 와 같은 컬럼 순서:
--     CREATE TEMP TABLE site_coords (plant_id int PRIMARY KEY, site text, lat float8, lon float8,
--                                    source text, confidence text);
--     COPY pg_temp.site_coords FROM STDIN WITH (FORMAT csv, HEADER);  -- 이어서 CSV 내용과 \. 한 줄
--     CSV 파일은 CRLF 다. CR 을 지우고(tr -d '\r') 넣어야 \. 줄과 줄바꿈이 맞는다.
SET LOCAL plpgsql.check_asserts = on;

CREATE TEMP TABLE unit_map ON COMMIT DROP AS
SELECT *, CASE plant_id WHEN 1635 THEN 1633 ELSE plant_id END AS unit_id  -- 제주 2호기 병합
FROM (VALUES
    -- 남동
    (74,'영흥 석탄','1'), (75,'영흥 석탄','2'), (76,'영흥 석탄','3'),
    (77,'영흥 석탄','4'), (78,'영흥 석탄','5'), (79,'영흥 석탄','6'),
    (66,'삼천포 석탄','3'), (67,'삼천포 석탄','4'), (68,'삼천포 석탄','5'), (69,'삼천포 석탄','6'),
    (70,'여수 석탄','1'), (71,'여수 석탄','2'),
    (72,'영동 바이오매스','1'), (73,'영동 바이오매스','2'),
    (56,'분당 복합','CG1'), (57,'분당 복합','CG2'), (58,'분당 복합','CG3'), (59,'분당 복합','CG4'),
    (60,'분당 복합','CG5'), (61,'분당 복합','CG6'), (62,'분당 복합','CG7'), (63,'분당 복합','CG8'),
    (64,'분당 복합','CS1'), (65,'분당 복합','CS2'),
    (80,'분당 연료전지','2'), (81,'분당 연료전지','3'), (82,'분당 연료전지','4'),
    (83,'분당 연료전지','5'), (84,'분당 연료전지','6-1'), (85,'분당 연료전지','6-2'),
    (87,'여수 연료전지','1'), (86,'안산 연료전지','1'),
    (53,'영흥 소수력','1'), (54,'영흥 소수력','2'), (55,'영흥 소수력','3'), (52,'삼천포 소수력','1'),
    (46,'영흥 풍력','1'), (43,'영흥 풍력','2'), (45,'삼천포 풍력','1'),
    (42,'어음 풍력','1'), (44,'군위 화산 풍력','1'),
    (24,'영흥 태양광','1'), (40,'영흥 태양광','2'), (20,'영흥 태양광','#3_1'),
    (29,'영흥 태양광','#3_2'), (32,'영흥 태양광','#3_3'), (34,'영흥 태양광','#5'),
    (31,'삼천포 태양광','1'), (36,'삼천포 태양광','2'), (22,'삼천포 태양광','3'), (28,'삼천포 태양광','4'),
    (27,'삼천포 태양광','#5_1'), (21,'삼천포 태양광','#5_2'), (37,'삼천포 태양광','#6'),
    (30,'탑선 태양광','1'), (35,'탑선 태양광','3'),
    (39,'구미 태양광','1'), (23,'여수 태양광','1'), (25,'영동 태양광','1'), (41,'예천 태양광','1'),
    (38,'경상대 태양광','1'), (19,'광양항세방 태양광','1'), (26,'고흥만 수상 태양광','1'),
    (33,'두산엔진MG 태양광','1'),
    -- 남부
    (1606,'하동 태양광','1'), (1607,'하동 태양광','2'), (1608,'하동 태양광','3'), (1611,'하동 태양광','6'),
    (1609,'하동 대송리 태양광','4'), (1610,'하동 대송리 태양광','5'),
    (1,'신인천 태양광','소내'), (8,'신인천 태양광','전망대'), (9,'신인천 태양광','해수구취수구'),
    (10,'신인천 태양광','주차장'), (12,'신인천 태양광','북측부지'), (13,'신인천 태양광','1·2단계 주차장'),
    (14,'부산 태양광','본부 1'), (15,'부산 태양광','본부 2'), (5,'부산 태양광','복합자재창고'),
    (6,'부산 태양광','수처리장'), (7,'부산 태양광','1400kWp'),
    (16,'삼척 태양광','소내 1'), (17,'삼척 태양광','소내 2'), (18,'삼척 태양광','소내 3'), (1587,'삼척 태양광','소내 4'),
    (3,'남제주 태양광','소내'), (1593,'영월 태양광','본부'), (1594,'영월 태양광','철도부지'),
    (4,'부산신항 태양광','1'), (11,'부산역 선상주차장 태양광','1'), (2,'이천D 태양광','1'),
    (1598,'하동변전소 태양광','1'), (1599,'하동보건소 태양광','1'), (1612,'하동정수장 태양광','1'),
    (1597,'하동공설운동장 태양광','1'), (1613,'하동하수처리장 태양광','1'),
    (1596,'인천수산정수장 태양광','1'), (1595,'위미2리 태양광','1'), (1616,'행원 태양광','1'),
    (1588,'성산 풍력','1'), (1589,'성산 풍력','2'), (51,'한경 풍력','1'), (1615,'한경 풍력','2'),
    -- 중부
    (1622,'보령 태양광','1'), (1623,'보령 태양광','3'), (1624,'보령 태양광','4'), (1619,'보령 태양광','수상'),
    (1625,'보령 태양광','순수드림센터'), (1617,'보령 태양광','에너지월드'),
    (1630,'인천 태양광','1'), (1631,'인천 태양광','2'), (1632,'인천 태양광','3'),
    (1626,'인천 아시아드 태양광','1'), (1627,'인천 아시아드 태양광','2'),
    (1634,'제주 태양광','1'), (1633,'제주 태양광','2'), (1635,'제주 태양광','2'), (1636,'제주대 태양광','1'),
    (1640,'성읍 태양광','1'), (1641,'성읍 태양광','2'), (1639,'세종 태양광','1'), (1644,'신보령 태양광','1'),
    (1620,'보령 소수력','1'), (1621,'보령 소수력','2'), (1642,'신보령 소수력','1'), (1643,'신보령 소수력','2'),
    (1618,'보령 연료전지','2'), (1628,'인천 연료전지','1단계'), (1629,'인천 연료전지','2단계'),
    (1638,'세종 연료전지','1'), (1637,'상명 풍력','1'),
    -- 동서, 농어촌, 서부
    (561,'당진 태양광','본관'), (560,'당진 태양광','자재창고'), (562,'당진 태양광','수상'),
    (564,'동해 태양광','1'), (563,'울산 태양광','#1'),
    (140,'영암 태양광','통합'), (141,'영암 태양광','1차'), (142,'영암 태양광','2차'), (143,'율치 태양광','1'),
    (49,'장흥 풍력','1'), (50,'화순 풍력','1')
) v(plant_id, site_name, unit_no);

-- 입력 검사
DO $$
BEGIN
    ASSERT NOT EXISTS (SELECT FROM catalog.site) AND NOT EXISTS (SELECT FROM catalog.unit), '이미 적재된 DB';
    ASSERT (SELECT count(*)=142 AND count(DISTINCT plant_id)=142 FROM pg_temp.unit_map), '묶음표 142행 아님';
    ASSERT NOT EXISTS (SELECT FROM pg_temp.unit_map m FULL JOIN pg_temp.old_plants p USING (plant_id)
        WHERE m.unit_id IS NULL OR p.operator IS NULL), '묶음표와 old_plants 불일치';
    ASSERT NOT EXISTS (SELECT FROM pg_temp.old_plants p FULL JOIN pg_temp.old_quality q USING (plant_id)
        WHERE p.operator IS NULL OR q.data_quality IS NULL), 'old_plants 와 old_quality 불일치';
    ASSERT (SELECT count(*)=58 FROM pg_temp.site_coords) AND NOT EXISTS (
        SELECT FROM pg_temp.site_coords c LEFT JOIN pg_temp.unit_map m USING (plant_id)
        WHERE m.plant_id IS NULL OR c.lat IS NULL OR c.lon IS NULL
           OR c.confidence IS NULL OR c.confidence NOT IN ('정확','부지근사','추정')), '좌표 CSV 이상';
    ASSERT NOT EXISTS (SELECT FROM pg_temp.old_quality WHERE data_quality NOT IN ('정상','미검증','시간별무효','전면무효')
        OR (data_quality='정상' AND (hourly_valid_from, daily_valid_from, daily_valid_to)
            IS DISTINCT FROM (date '1900-01-01', date '1900-01-01', date '2999-12-31'))
        OR (data_quality='시간별무효' AND (daily_valid_from IS NULL OR daily_valid_to IS NULL))), '모르는 품질 판정';
END $$;

-- 발전소. 번호는 다시 채워도 같도록 소속 호기의 최소 번호 순으로 매긴다.
INSERT INTO catalog.site (site_id, site_name, fuel_type, operator, region, lat, lon, coord_quality, address, sido, sigungu)
OVERRIDING SYSTEM VALUE
WITH point AS (  -- 호기별 좌표: CSV 우선, 없으면 옛 값
    SELECT m.site_name, coalesce(c.lat, p.lat) AS lat, coalesce(c.lon, p.lon) AS lon,
           CASE WHEN c.confidence = '정확' THEN 1 WHEN c.confidence = '부지근사' THEN 2 WHEN c.confidence = '추정' THEN 3
                -- 옛 값의 정확도는 docs/plant-coordinates-audit.md 의 신뢰도를 따른다
                WHEN plant_id IN (2,4,11) THEN 1                                       -- 발전사 공시 좌표
                WHEN plant_id IN (16,17,18,19,23,26,38,39,41,51,140,141,142) THEN 3    -- 읍·면·리 중심, 오차 1km 이상
                ELSE 2 END AS rank
    FROM pg_temp.unit_map m JOIN pg_temp.old_plants p USING (plant_id)
    LEFT JOIN pg_temp.site_coords c USING (plant_id)
), spot AS (
    SELECT site_name, lat, lon, count(*) AS n, min(rank) AS rank FROM point GROUP BY 1,2,3
), coord AS (  -- 가장 많이 나온 점. 모두 다르면 중심점과 가장 낮은 정확도
    SELECT site_name,
           CASE WHEN max(n)=1 THEN avg(lat) ELSE (array_agg(lat ORDER BY n DESC, lat, lon))[1] END AS lat,
           CASE WHEN max(n)=1 THEN avg(lon) ELSE (array_agg(lon ORDER BY n DESC, lat, lon))[1] END AS lon,
           CASE WHEN max(n)=1 THEN max(rank) ELSE (array_agg(rank ORDER BY n DESC, lat, lon))[1] END AS rank
    FROM spot GROUP BY 1
), grouped AS (
    SELECT m.site_name, p.fuel_type, p.operator,
           CASE plant_id WHEN 42 THEN 'jeju' ELSE p.region END AS region,  -- 어음은 제주 애월읍. 옛 값 mainland 는 오류
           min(m.unit_id) AS first_unit, max(p.address) AS address, max(p.sido) AS sido, max(p.sigungu) AS sigungu
    FROM pg_temp.unit_map m JOIN pg_temp.old_plants p USING (plant_id) GROUP BY 1,2,3,4
)
SELECT row_number() OVER (ORDER BY first_unit), site_name, fuel_type, operator, region, lat, lon,
       (ARRAY['exact','site_approx','estimated'])[rank], address, sido, sigungu
FROM grouped JOIN coord USING (site_name);

-- 호기. 번호는 옛 plant_id 를 그대로 쓴다.
INSERT INTO catalog.unit (unit_id, site_id, unit_no, source_name, is_aggregate, official_code,
                          install_angle, module_spec, inverter_spec, note)
OVERRIDING SYSTEM VALUE
SELECT m.unit_id, s.site_id, m.unit_no, p.plant_name, q.is_aggregate, p.official_code,
       p.install_angle, p.module_spec, p.inverter_spec,
       -- 미검증 호기는 품질 행이 없으므로 안내를 여기 남긴다. 풍력의 "시각 ±1시간 불확실"은 2026-12-03 에 해소돼 버린다
       nullif(concat_ws(E'\n', CASE WHEN q.data_quality='미검증' AND p.fuel_type<>'wind' THEN q.data_quality_note END,
              CASE WHEN s.site_name='분당 복합' THEN '용량은 일부러 비움: 실측 최대 발전이 호기 정격을 크게 넘어 블록 합계로 보고된 것으로 추정' END,
              n.note), '')
FROM pg_temp.unit_map m
JOIN pg_temp.old_plants p USING (plant_id)
JOIN pg_temp.old_quality q USING (plant_id)
JOIN catalog.site s ON s.site_name=m.site_name
LEFT JOIN (VALUES
    (2,    '2023년 종료'),
    (7,    '공식 이름은 부산1400kWp발전소'),
    (11,   '2023년 종료'),
    (49,   '2026-10-21 에 이름 표기가 달라 갈렸던 두 계열을 병합'),
    (50,   '2026-10-21 에 이름 표기가 달라 갈렸던 두 계열을 병합'),
    (84,   '6단계 전체 8.35MW. 6-1, 6-2 로 나눈 용량은 미상'),
    (85,   '6단계 전체 8.35MW. 6-1, 6-2 로 나눈 용량은 미상'),
    (1609, '남부발전은 하동 소내 합계에 넣는다'),
    (1610, '남부발전은 하동 소내 합계에 넣는다'),
    (1616, '원천 이름은 행원소수력이지만 설비는 6kW 태양광. 품질 구간 참고'),
    (1633, '옛 plant_id 1635(jeju-pv-2)를 병합. 원천이 2024-08-01 에 이름을 바꿈')
) n(plant_id, note) USING (plant_id)
WHERE m.plant_id = m.unit_id;

-- 새 번호가 옛 번호(병합돼 사라진 1635 포함)와 겹치지 않게 한다.
SELECT setval(pg_get_serial_sequence('catalog.site','site_id'), (SELECT max(site_id) FROM catalog.site)),
       setval(pg_get_serial_sequence('catalog.unit','unit_id'), (SELECT max(plant_id) FROM pg_temp.old_plants));

-- 수집키. source_unit_no 는 옛 plants.unit_no 다 (옛 유일키 operator, source_key, unit_no 유지).
INSERT INTO catalog.unit_collector_key (operator, collector_key, source_unit_no, unit_id, valid_from, valid_to)
SELECT p.operator, p.source_key, p.unit_no, m.unit_id,
       CASE plant_id WHEN 1633 THEN date '2024-08-01' END, CASE plant_id WHEN 1635 THEN date '2024-07-31' END
FROM pg_temp.unit_map m JOIN pg_temp.old_plants p USING (plant_id);

-- 용량. 증설 이력을 모르므로 한 호기 한 행, 기간 무한.
INSERT INTO catalog.unit_capacity (unit_id, capacity_mw, note)
SELECT m.unit_id, p.capacity_mw, '옛 plants.capacity_mw'
FROM pg_temp.unit_map m JOIN pg_temp.old_plants p USING (plant_id) WHERE p.capacity_mw IS NOT NULL;

-- 품질 구간. 옛 1900-01-01, 2999-12-31 은 열린 끝으로 바꾼다. 미검증은 행을 만들지 않는다.
INSERT INTO catalog.unit_data_quality (unit_id, valid_period, granularity, quality, reason, note)
WITH q AS (
    SELECT plant_id AS unit_id, data_quality AS dq, hourly_valid_from AS hour_from,
           nullif(daily_valid_from, '1900-01-01') AS day_from,
           nullif(daily_valid_to, '2999-12-31') + 1 AS day_end, data_quality_note AS note
    FROM pg_temp.old_quality
)
SELECT unit_id, daterange(NULL,NULL), 'all', 'valid', NULL, note FROM q WHERE dq='정상'
UNION ALL SELECT unit_id, daterange(NULL,NULL), 'all', 'invalid', 'monthly_prorated', note FROM q WHERE dq='전면무효'
UNION ALL SELECT unit_id, daterange(NULL,hour_from), 'hourly', 'invalid',
                 CASE unit_id WHEN 23 THEN 'daily_total_only' ELSE 'ess_metering' END, note FROM q WHERE dq='시간별무효'
UNION ALL SELECT unit_id, daterange(hour_from,NULL), 'hourly', 'valid', NULL, note
          FROM q WHERE dq='시간별무효' AND hour_from IS NOT NULL
UNION ALL SELECT unit_id, daterange(day_from,day_end), 'daily', 'valid', NULL, note FROM q WHERE dq='시간별무효'
UNION ALL SELECT unit_id, daterange(NULL,day_from), 'daily', 'invalid', 'day_carryover', note
          FROM q WHERE dq='시간별무효' AND day_from IS NOT NULL
UNION ALL SELECT unit_id, daterange(day_end,NULL), 'daily', 'invalid', 'all_zero', note
          FROM q WHERE dq='시간별무효' AND day_end IS NOT NULL
-- 2026-12 조사에서 새로 확인한 구간 (021-site-grouping.md)
UNION ALL VALUES
    (1616, daterange('2013-01-01','2014-10-06'), 'all', 'invalid', 'other_source_mixed', '소수력 값 혼입 추정. 남부발전 확인 필요'),
    (1616, daterange('2023-09-01','2026-03-01'), 'all', 'invalid', 'other_source_mixed', '소수력 값 혼입 추정. 남부발전 확인 필요'),
    (1633, daterange('2025-04-01','2025-08-20'), 'all', 'suspect', 'all_zero', '종일 0. 중간 4일(6/26, 7/17, 7/21, 8/14)은 행이 없음. 원인 불명'),
    (1634, daterange('2021-01-01',NULL), 'all', 'invalid', 'all_zero', '철거 추정. 옛 DB 에서 지운 0 값이 재적재로 되살아남');

-- 변환 검증
DO $$
BEGIN
    ASSERT (SELECT count(*)=66 FROM catalog.site), '발전소 66곳 아님';
    ASSERT (SELECT count(*)=141 FROM catalog.unit), '호기 141기 아님';
    ASSERT (SELECT count(*)=142 AND count(DISTINCT unit_id)=141 FROM catalog.unit_collector_key), '수집키 142개 아님';
    ASSERT (SELECT array_agg((operator,units,sites)::text ORDER BY operator) =
                   ARRAY['(dongseo,5,3)','(jungbu,27,14)','(nambu,39,20)','(namdong,64,25)','(nongeochon,4,2)','(seobu,2,2)']
            FROM (SELECT operator, count(*) AS units, count(DISTINCT site_id) AS sites
                  FROM catalog.unit JOIN catalog.site USING (site_id) GROUP BY 1) x), '운영사별 수가 묶음표 요약과 다름';
    ASSERT NOT EXISTS (SELECT FROM catalog.site WHERE site_name NOT LIKE '% ' || CASE fuel_type
        WHEN 'solar' THEN '태양광' WHEN 'wind' THEN '풍력' WHEN 'coal' THEN '석탄' WHEN 'combined' THEN '복합'
        WHEN 'biomass' THEN '바이오매스' WHEN 'fuel_cell' THEN '연료전지' ELSE '소수력' END), '이름과 발전원 불일치';
    ASSERT NOT EXISTS (SELECT FROM catalog.site WHERE lat IS NULL OR lat NOT BETWEEN 33 AND 38.7 OR lon NOT BETWEEN 125 AND 130
        OR (region='jeju') <> (lat < 34)), '좌표 누락 또는 지역 불일치';
    ASSERT NOT EXISTS (SELECT FROM pg_temp.unit_map m JOIN pg_temp.old_plants p USING (plant_id)
        GROUP BY m.site_name HAVING count(DISTINCT address)>1 OR count(DISTINCT sido)>1 OR count(DISTINCT sigungu)>1), '한 발전소에 주소 여러 개';
    ASSERT (SELECT bool_and(unit_id = CASE plant_id WHEN 1635 THEN 1633 ELSE plant_id END) AND count(*)=142
            FROM pg_temp.old_plants p JOIN catalog.unit_collector_key k
              ON (k.operator,k.collector_key,k.source_unit_no)=(p.operator,p.source_key,p.unit_no)), '수집키가 다른 호기를 가리킴';
    ASSERT NOT EXISTS (SELECT FROM pg_temp.old_plants p LEFT JOIN catalog.unit_capacity c ON c.unit_id=p.plant_id
        WHERE p.capacity_mw IS DISTINCT FROM c.capacity_mw), '용량 불일치';
    -- 경계 전후 날짜마다 옛 판정식과 새 구간을 맞춰 본다. 새로 추가한 세 호기는 제외.
    ASSERT NOT EXISTS (
        WITH day AS (
            SELECT DISTINCT b + o AS d FROM (
                SELECT unnest(ARRAY[hourly_valid_from,daily_valid_from,daily_valid_to]) AS b FROM pg_temp.old_quality
                UNION SELECT current_date) x, generate_series(-1,1) o
            WHERE b + o BETWEEN '1900-01-01' AND '2999-12-31'
        ), old AS (
            SELECT plant_id AS unit_id, d, grain, CASE data_quality WHEN '정상' THEN 'valid' WHEN '전면무효' THEN 'invalid'
                WHEN '시간별무효' THEN CASE WHEN CASE grain WHEN 'hourly' THEN d >= hourly_valid_from
                    ELSE d BETWEEN daily_valid_from AND daily_valid_to END THEN 'valid' ELSE 'invalid' END END AS quality
            FROM pg_temp.old_quality, day, (VALUES ('hourly'),('daily')) g(grain)
            WHERE plant_id NOT IN (1616,1633,1634,1635)
        )
        SELECT FROM old LEFT JOIN catalog.unit_data_quality n
            ON n.unit_id=old.unit_id AND n.valid_period @> old.d AND n.granularity IN (old.grain,'all')
        WHERE n.quality IS DISTINCT FROM old.quality), '품질 구간이 옛 판정과 다름';
END $$;

-- 사람이 볼 요약
SELECT operator, count(DISTINCT site_id) AS sites, count(*) AS units, count(capacity_mw) AS with_capacity,
       round(sum(capacity_mw)::numeric,3) AS capacity_mw
FROM research.unit GROUP BY ROLLUP (operator) ORDER BY operator;
SELECT coord_quality, count(*) FROM catalog.site GROUP BY 1 ORDER BY 1;
SELECT granularity, quality, reason, count(*) FROM catalog.unit_data_quality GROUP BY 1,2,3 ORDER BY 1,2,3;
