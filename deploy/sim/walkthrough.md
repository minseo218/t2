# 맨 우분투 컨테이너에 손으로 깔기

compose 는 깔리는 과정을 엔트리포인트 안에 숨깁니다. 여기서는 **아무것도 안 깔린 우분투 한 대**를 띄워서 한 줄씩 손으로 깝니다 — 실제 서버에 들어가서 하는 것과 순서가 같습니다.

| | |
|---|---|
| `t2-server` | 판정하는 쪽. 포트 8420 |
| `t2-gpu-07` | 볼 쪽. 포트 안 엽니다 |

저장소는 두 컨테이너 모두 `/src` 에 **읽기 전용**으로 붙입니다. install.sh 가 알아서 복사해서 빌드합니다.

---

## 0. 망 하나

서로 이름으로 부르려면 사용자 정의 네트워크가 있어야 합니다. 기본 bridge 는 이름 해석이 안 됩니다.

```bash
docker network create t2net
```

---

## 1. 판정 서버

### 1-1. 맨 우분투를 띄웁니다

```bash
docker run -dit --name t2-server --hostname t2-server --network t2net -p 8420:8420 -v /Users/minseo/AIProject/OSS/t2:/src:ro ubuntu:24.04 bash
```

안에 t2 는 없습니다. 파이썬도 아직입니다.

### 1-2. 파이썬과 curl

T2 가 요구하는 건 파이썬 3.11 이상 하나입니다. 우분투 24.04 는 기본이 3.12 라 그냥 깔면 됩니다 (RHEL 9·Ubuntu 22.04 는 여기서 걸립니다 — install.sh 가 그 얘기를 합니다).

```bash
docker exec t2-server bash -c 'apt-get update -qq && apt-get install -y -qq python3 python3-venv curl ca-certificates'
```

### 1-3. 뭘 할지 먼저 봅니다

아무것도 안 하고 찍기만 합니다.

```bash
docker exec t2-server /src/deploy/install.sh server --bind 0.0.0.0 --no-systemd --dry-run
```

```
2. 할 일
  역할      server
  엔진      /opt/t2/venv
  팩        /opt/t2/packs
  발생 기록 /var/lib/t2/server.db
  들을 곳   0.0.0.0:8420
```

### 1-4. 깝니다

컨테이너에는 systemd 가 없어서 `--no-systemd` 입니다. 유닛을 안 만들고 띄울 명령만 알려줍니다.

```bash
docker exec t2-server /src/deploy/install.sh server --bind 0.0.0.0 --no-systemd
```

`1. 파이썬` → `3. 엔진` → `4. 팩 — 레코드 N 건 · 검증 통과` 까지 찍히면 된 것입니다.

### 1-5. 띄웁니다

```bash
docker exec -d t2-server /opt/t2/venv/bin/t2 serve --packs /opt/t2/packs --db /var/lib/t2/server.db --bind 0.0.0.0 --port 8420
```

```bash
curl -s http://localhost:8420/health
```

`{"schema":1,"ok":true,"records":N}` 이 나오면 판정하는 쪽은 끝입니다. 화면은 http://localhost:8420/ 입니다.

---

## 2. 볼 서버

### 2-1. 또 맨 우분투

포트를 안 엽니다. 볼 쪽은 아무것도 안 듣습니다.

```bash
docker run -dit --name t2-gpu-07 --hostname gpu-07 --network t2net -v /Users/minseo/AIProject/OSS/t2:/src:ro ubuntu:24.04 bash
```

```bash
docker exec t2-gpu-07 bash -c 'apt-get update -qq && apt-get install -y -qq python3 python3-venv curl ca-certificates procps'
```

### 2-2. 깝니다

```bash
docker exec t2-gpu-07 /src/deploy/install.sh agent --server http://t2-server:8420 --no-systemd
```

`--server` 가 없으면 거부합니다. 줄을 어디로 보낼지 모르는 agent 는 의미가 없어서입니다.

### 2-3. 상시 사실을 한 번 올립니다

**장애 때 뜨는 게 아닙니다.** 버전 축은 멀쩡할 때 미리 올라가 있어야 합니다.

```bash
docker exec t2-gpu-07 /opt/t2/venv/bin/t2 collect --packs /opt/t2/packs --standing --out /tmp/standing.yaml
```

```
수집 — 구성 요소 N개, 로그 0개, 못 뜬 것 M개
  dcgm 버전: 명령이 없습니다 — dcgmi
```

못 뜬 게 많은 게 정상입니다. 컨테이너에 GPU 도 `nvidia-smi` 도 없습니다 — **안 깔린 명령은 실패가 아니라 이유와 같이 적히는 것**이고, 그게 여기서 그대로 보입니다.

```bash
docker exec t2-gpu-07 curl -sfT /tmp/standing.yaml http://t2-server:8420/standing/gpu-07
```

### 2-4. 줄을 흘려보냅니다

진짜 서버라면 `journalctl -k -f` 입니다. 컨테이너에는 커널 로그가 없으니 가짜 파일 하나를 tail 합니다.

```bash
docker exec t2-gpu-07 touch /var/log/fake-kern.log
```

```bash
docker exec -d t2-gpu-07 sh -c 'tail -n0 -F /var/log/fake-kern.log | /opt/t2/venv/bin/t2 send --server http://t2-server:8420 --host gpu-07 --source journal'
```

---

## 3. 장애를 냅니다

```bash
cd /Users/minseo/AIProject/OSS/t2/deploy/sim && ./scenario.sh all
```

손으로 한 줄 넣어 보려면:

```bash
docker exec t2-gpu-07 sh -c "echo 'kernel: Out of memory: Killed process 31847 (python) total-vm:68492112kB' >> /var/log/fake-kern.log"
```

---

## 4. 봅니다

```bash
curl -s http://localhost:8420/episodes | python3 -m json.tool
```

```bash
open http://localhost:8420/
```

```
  high  LNX-0001     OOM Killer가 프로세스를 종료했습니다
        gpu-07       11-17 21:40 ~ 21:40   1건   진행중
  high  GPU-XID-048  Xid 48 — Double Bit ECC Error
        gpu-07  PCI:0000:3b:00.0   21:40 ~ 21:41   2건
```

`noise` 로 넣은 줄은 **어디에도 안 보입니다.** 안 걸린 줄은 안 남습니다.

---

## 치우기

```bash
docker rm -f t2-server t2-gpu-07 && docker network rm t2net
```

---

## 한 번에 하고 싶으면

위 과정을 엔트리포인트에 넣어 둔 compose 판이 옆에 있습니다 — [README.md](README.md).

```bash
docker compose up --build
```
