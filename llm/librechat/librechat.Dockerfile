# 연구원용 LibreChat — 공식 이미지에 운영 설정(librechat.yaml)과 skills 를 넣는다.
# 서버는 GHCR 에서 받기만 한다. 빌드는 저장소 루트 컨텍스트에서.
FROM ghcr.io/danny-avila/librechat:v0.8.7
COPY llm/librechat/librechat.yaml /app/librechat.yaml
COPY llm/librechat/skills /app/skill
