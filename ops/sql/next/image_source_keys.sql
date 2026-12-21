-- Preserve separate AI Hub source records when the image bytes are identical.
BEGIN;
SET LOCAL ROLE document_owner;
ALTER TABLE image.image
    ADD CONSTRAINT image_storage_root_file_path_key UNIQUE (storage_root, file_path),
    DROP CONSTRAINT image_file_sha256_key;
CREATE INDEX image_file_sha256_idx ON image.image (file_sha256);
COMMENT ON COLUMN image.image.file_sha256 IS '개별 영상 SHA-256. 동일 내용 탐지용이며 서로 다른 원본 이름과 라벨은 보존';
COMMIT;
