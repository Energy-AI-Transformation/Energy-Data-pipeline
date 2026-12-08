# Energy-Data-pipeline Makefile
# 운영 compose 는 코드 없는 배포 폴더(DEPLOY_DIR)의 사본이다. README '배포' 참고.

DEPLOY_DIR ?= $(HOME)/energy-pipeline
COMPOSE = docker compose --project-directory $(DEPLOY_DIR) -f $(DEPLOY_DIR)/docker-compose.yml

.PHONY: up down logs logs-worker pull deploy sync-compose ps ui db

## 스택 시작
up:
	$(COMPOSE) up -d

## 스택 종료
down:
	$(COMPOSE) down

## 전체 로그 확인
logs:
	$(COMPOSE) logs -f

## 워커 로그만 확인
logs-worker:
	$(COMPOSE) logs -f pv-worker

## GHCR 새 이미지 받기 + 반영 (일정 재등록 포함)
pull:
	$(COMPOSE) pull
	$(COMPOSE) up -d
	docker image prune -f  # pull 로 태그가 빠진 옛 이미지만 지운다(컨테이너가 쓰는 것은 남는다)

## 저장소 compose 를 배포 폴더로 복사 (compose 를 고쳤을 때)
sync-compose:
	cp ops/docker/docker-compose.yml $(DEPLOY_DIR)/docker-compose.yml

## 일정만 재등록 (이미지 그대로)
deploy:
	$(COMPOSE) up pv-deployer --no-deps

## 컨테이너 상태 확인
ps:
	$(COMPOSE) ps

## Prefect UI 접속 주소 출력 (localhost 전용 바인딩)
ui:
	@echo "Prefect UI: http://localhost:4400"

## DB 접속 (psql)
db:
	$(COMPOSE) exec pv-db psql -U pv -d pv
