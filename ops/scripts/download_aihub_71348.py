"""AI Hub 71348 (태양광 발전현황·적지분석) 원본 ZIP 을 NAS iSCSI 로 바로 받는다.

응답 tar 를 스트리밍으로 풀어 `.partN` 조각을 NAS 위 파일 하나에 이어 쓴다. tar·조각 파일을 만들지 않고,
로컬 디스크에는 아무것도 쓰지 않는다. CRC 전수 검사를 통과한 ZIP 만 최종 이름을 얻는다.
aiohttp 전송 2개와 ZIP 검증 1개를 병행한다. .ready는 전송을 마쳐 재시작해도 검증부터 진행한다.
미완성 .zip은 서버가 Range를 무시하므로 처음부터 받는다.

실행(systemd, 로컬은 읽기 전용으로 격리. PrivateUsers 가 없으면 사용자 systemd 는 격리 설정을 조용히 무시한다):
  systemd-run --user --unit=aihub-71348-download --collect \
    -p Restart=on-failure -p RestartSec=600 -p StartLimitIntervalSec=86400 -p StartLimitBurst=5 \
    -p PrivateUsers=yes -p ProtectSystem=strict -p ProtectHome=read-only \
    -p ReadWritePaths=/mnt/iscsi/pv-images/aihub_71348 \
    -p WorkingDirectory=/mnt/nvme/Energy-Data-pipeline \
    /mnt/nvme/Energy-Data-pipeline/.venv/bin/python -B -u ops/scripts/download_aihub_71348.py
진행: journalctl --user -u aihub-71348-download -f
검증: cd /mnt/iscsi/pv-images/aihub_71348 && sha256sum -c SHA256SUMS.downloaded
자체 점검: python ops/scripts/download_aihub_71348.py --self-test
"""
import sys

if __package__:
    from .download_aihub import main
else:
    from download_aihub import main

if __name__ == "__main__":
    sys.argv.extend(["--dataset", "71348"])
    main()
