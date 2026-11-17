# 설치

서버가 **둘**입니다. 역할이 다르고, 깔리는 것도 다릅니다.

| | 어디에 | 무엇을 | 상주 |
|---|---|---|---|
| **server** | 장애가 **안 나는** 서버 | 받아서 판정하고 모읍니다. 화면도 여기 | 함 · 포트 1개 |
| **agent** | 장애가 **날 수 있는** 서버 | 버전을 하루 한 번 올리고 줄을 흘려보냅니다 | 안 함 · 포트 안 엶 |

장애 시점에 장애 난 서버에서 돌아야 하는 코드가 없습니다. 그 서버는 그때 멀쩡하지 않고, 로그는 이미 흘러갔을 수 있어서입니다.

## 한 줄로

```bash
sudo ./deploy/install.sh server --bind 0.0.0.0
sudo ./deploy/install.sh agent --server http://t2:8420
```

**먼저 `--dry-run` 으로 보세요.** 무엇을 할지만 찍고 아무것도 안 합니다.

```bash
./deploy/install.sh server --dry-run
```

systemd 가 있으면 **설치가 끝나면서 알아서 뜹니다.** 없는 곳(컨테이너 등)에서는
`--start` 를 주면 깔고 나서 바로 띄웁니다.

```bash
./deploy/install.sh server --bind 0.0.0.0 --no-systemd --start
```

포그라운드로 띄웁니다. 스크립트가 `&` 로 띄우고 끝나면 **아무도 안 보는 고아**가
남습니다 — 죽어도 안 살아나고, 로그도 없고, 끄려면 `pkill` 입니다. 자리를
넘겨주면 `Ctrl-C` 로 끄고 로그도 그대로 보입니다.

## 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--server URL` | — | 판정 서버 주소. **`agent` 에 필수** |
| `--prefix 경로` | `/opt/t2` | 엔진(`venv/`)과 팩(`packs/`)이 깔릴 곳 |
| `--state 경로` | `/var/lib/t2` | 발생 기록(`server.db`). `server` 만 |
| `--port 번호` | `8420` | `server` 만 |
| `--bind 주소` | `127.0.0.1` | 누가 접속할 수 있는지. `server` 만 |
| `--user 이름` | `t2` | 서비스를 돌릴 계정. systemd 쓸 때만 |
| `--wheel 파일` | — | 미리 만든 휠로 깝니다. 없으면 소스에서 빌드 |
| `--no-systemd` | 끔 | 유닛을 안 만듭니다. 띄울 명령만 알려줍니다 |
| `--start` | 끔 | 깔고 나서 **바로 띄웁니다**(포그라운드). systemd 없을 때 |
| `--dry-run` | 끔 | 찍기만 하고 아무것도 안 합니다 |

### `--bind` 를 꼭 보세요

```
127.0.0.1   자기 자신만        ← 기본값. 안전한 쪽이 기본입니다
0.0.0.0     아무나
```

**인증이 없습니다.** 열어 두면 아무나 발생 기록을 넣을 수 있고, 발생 기록은 장애 보고의 근거가 됩니다. 바깥에 열려면 셋 중 하나를 하세요.

| | |
|---|---|
| 사내망만 (권장) | `--bind 0.0.0.0` + 방화벽으로 사내 대역만 |
| 앞단을 둠 | `--bind 127.0.0.1` + nginx 에서 basic auth / mTLS |
| 혼자 보기 | `--bind 127.0.0.1` + `ssh -L 8420:localhost:8420` |

## 깔리고 나면

```
/opt/t2/venv            엔진
/opt/t2/packs           팩 (레코드)
/var/lib/t2/server.db   발생 기록 — server 만
```

**엔진과 팩은 따로입니다.** 레코드가 매일 바뀌는데 휠에 넣으면 판 올릴 때마다 지식이 굳습니다. 팩만 갱신할 때는 덮고 재시작하면 됩니다.

```bash
sudo tar xzf packs.tgz -C /opt/t2 && sudo systemctl restart t2
```

### server

```bash
systemctl status t2
curl -s http://localhost:8420/health     # {"schema":1,"ok":true,"records":9}
```

화면은 `http://<서버>:8420/` 입니다.

### agent

```bash
systemctl status t2-send                 # 줄을 보내는 중인지
cat /etc/cron.d/t2-standing              # 상시 사실 올리는 cron
```

**커널이나 드라이버를 올렸으면 그 자리에서 상시 사실을 한 번 더 올리세요.** 안 그러면 업그레이드 직후 — 제일 위험한 때 — 버전 축이 어제 기준으로 답합니다.

```bash
/opt/t2/venv/bin/t2 collect --packs /opt/t2/packs --standing --out /tmp/s.yaml \
  && curl -sfT /tmp/s.yaml "http://t2:8420/standing/$(hostname)"
```

## 사양

| | |
|---|---|
| CPU | **1 vCPU** (수십 대 붙이면 2) |
| 메모리 | **1GB** (실측 RSS 30MB) |
| 디스크 | **10GB** (발생 기록 1건 ≈ 210바이트) |
| 파이썬 | **3.11 이상** |

GPU·루트 권한·바깥 인터넷 다 필요 없습니다.

## 막히는 데

| 메시지 | 뜻 |
|---|---|
| `파이썬 3.11 이상이 필요합니다` | 배포판 기본이 3.9·3.10 인 곳이 많습니다. **제일 흔합니다** |
| `venv 를 못 만들었습니다` | `apt-get install -y python3-venv` |
| `레코드 0 건` | 팩이 안 깔렸습니다. `--prefix` 를 확인하세요 |
| `팩 디렉터리가 없습니다` | 엔진만 깔리고 팩이 없습니다. 고장이 아니라 다음 단계입니다 |

## 더 자세히

- [docs/install.md](../docs/install.md) — 손으로 까는 법, 수집이 막히는 자리, 폐쇄망, 안 되는 것
- [docs/judging.md](../docs/judging.md) — 판정 규칙
