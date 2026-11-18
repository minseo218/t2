# 도커 시뮬레이션

서버 **설치부터** 에이전트가 줄을 흘려보내고 판정이 뜨는 데까지, 실제 서버 두 대를 쓰지 않고 그대로 해 봅니다.

이 문서는 **한 번에 띄우는 compose 판**입니다. 맨 우분투에 한 줄씩 손으로 까는 과정을 보려면 [walkthrough.md](walkthrough.md) 쪽입니다.

| 컨테이너 | 역할 | 무엇을 |
|---|---|---|
| `t2-server` | 판정하는 쪽 | `install.sh server` 로 깔고 `t2 serve`. 화면은 http://localhost:8420/ |
| `t2-gpu-07` | 볼 쪽 | `install.sh agent` 로 깔고 상시 사실을 올린 뒤 줄을 흘려보냅니다 |

바탕 이미지에는 **t2 가 안 들어 있습니다.** 파이썬과 curl 뿐입니다 — `install.sh` 가 하는 일을 보려는 것이라서입니다. 저장소는 `/src` 에 읽기 전용으로 붙고, 빌드는 install.sh 가 복사해서 합니다.

## 1. 띄우기

```bash
cd deploy/sim
docker compose up --build
```

로그에 install.sh 의 단계가 그대로 찍힙니다 — 파이썬 고르기 → 할 일 → 엔진 → 팩 → 서비스.

```
1. 파이썬
  Python 3.12.3 — /usr/bin/python3
...
4. 팩
  레코드 ... 건
  검증 통과
```

agent 쪽은 서버가 살아날 때까지 기다렸다가 깔고, 상시 사실을 한 번 올린 뒤 `tail | t2 send` 로 붙어 있습니다.

## 2. 장애 넣기

다른 터미널에서:

```bash
cd deploy/sim
./scenario.sh all
```

| | |
|---|---|
| `./scenario.sh oom` | 메모리가 모자라 커널이 프로세스를 죽입니다 → `LNX-0001` |
| `./scenario.sh xid48` | GPU 정정 불가 ECC → `GPU-XID-048` (두 번 나서 발생이 묶입니다) |
| `./scenario.sh noise` | 아무 레코드에도 안 걸리는 줄 → **안 남습니다** |

## 3. 보기

```bash
open http://localhost:8420/
```

```bash
curl -s http://localhost:8420/health
curl -s http://localhost:8420/episodes | python3 -m json.tool
curl -s http://localhost:8420/findings | python3 -m json.tool
```

agent 쪽 로그(`docker compose logs -f gpu-07`)에는 걸린 줄이 바로 찍힙니다.

## 4. 안에서 직접

```bash
docker compose exec t2-server /opt/t2/venv/bin/t2 verify --packs /opt/t2/packs
docker compose exec gpu-07   /opt/t2/venv/bin/t2 collect --packs /opt/t2/packs --standing
docker compose exec gpu-07   /opt/t2/venv/bin/t2 scan --env /src/examples/scan.sample.yaml
```

## 치우기

```bash
docker compose down -v
```

## 이 시뮬레이션으로 확인되는 것 / 안 되는 것

**확인됩니다** — install.sh 가 맨바닥에서 도는지, 팩이 깔리고 검증을 통과하는지, agent → server 로 줄이 흘러가는지, 상시 사실이 올라가 버전 축이 생기는지, 시그니처가 걸려 발생으로 묶이는지, 안 걸린 줄이 안 남는지.

**안 됩니다** — systemd 유닛(컨테이너라 `--no-systemd` 입니다), `/etc/cron.d/t2-standing` 의 실제 동작(cron 데몬이 없습니다), 진짜 `journalctl -k`, 실제 GPU·`nvidia-smi`·`dcgmi` 수집. 수집은 "명령이 없습니다" 로 적히고 나머지를 계속 뜹니다 — 그게 의도한 동작인지도 여기서 같이 보입니다.
