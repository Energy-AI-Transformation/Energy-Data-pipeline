# LibreChat 단일 입구(8099 UI / 8098 CSV). 설정을 이미지에 넣는다.
FROM nginx:alpine
COPY llm/librechat/nginx.conf /etc/nginx/nginx.conf
