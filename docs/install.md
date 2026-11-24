# 설치와 첫 동작 확인

서버 한 대에 T2를 올리고 실제로 도는지 보는 데까지입니다.

## 0. 먼저 알아야 할 것 — 엔진과 팩은 따로 받습니다

```
  pip install t2kb          엔진. 판정하는 규칙. 거의 안 바뀝니다
  git clone … packs/        팩. 알려진 문제 레코드. 매일 바뀝니다
```

**휠에 팩을 넣지 않습니다.** 넣으면 판을 올릴 때마다 지식이 굳습니다 — 레코드는
벤더 공지를 따라 매일 바뀌는데, 엔진 판올림을 기다려야 새 CVE를 압니다.
그래서 설치 직후 팩이 없는 건 고장이 아니라 다음 단계입니다.

팩 위치는 둘 중 하나로 알려줍니다.

```bash
t2 judge --env env.yaml --packs /opt/t2/packs
export T2_PACKS=/opt/t2/packs      # 한 번 적어두면 생략됩니다
```

## 1. 서버에 필요한 것

| | |
|---|---|
| Python | **3.11 이상** |
| 파이썬 의존성 | `pyyaml`, `packaging` 둘뿐입니다 |
| 네트워크 | **판정에는 필요 없습니다.** 폐쇄망에서 돕니다 |
| 데몬·포트 | **없습니다.** 돌 때만 뜨는 명령어입니다 |
| 권한 | 로그를 읽을 수 있어야 합니다 (→ §4) |

**장애 난 서버에 두는 건 명령뿐입니다.** 상주하지 않고 포트도 안 엽니다.
부를 때 떠서 명령 몇 개를 돌리고 죽습니다.

여러 대를 한 화면에서 보려면 판정하는 쪽을 따로 세웁니다(§6). 상주하고 포트를
여는 건 그쪽이고, 그쪽은 **장애가 안 난 서버**입니다.

## 2. 설치

> **한 줄로 끝내려면** `deploy/install.sh` 가 아래를 전부 합니다 — 파이썬 확인,
> venv, 엔진, 팩, systemd 유닛, 확인까지.
>
> ```bash
> sudo ./deploy/install.sh server --bind 0.0.0.0      # 판정하는 쪽
> sudo ./deploy/install.sh agent --server http://t2:8420   # 볼 쪽
> ```
>
> `--dry-run` 을 주면 **무엇을 할지만 찍고 아무것도 안 합니다.** 남의 서버에
> 처음 걸 때는 이걸 먼저 보세요.
>
> 옵션과 기본값은 [deploy/README.md](../deploy/README.md) 에 한 장으로 있습니다.
> 아래는 그 스크립트가 하는 일을 손으로 하는 방법이고, 뭐가 어디에 깔리는지
> 알아야 할 때 봅니다.

**한 번 받아서 둘 다 씁니다.** 저장소 하나에 엔진 소스와 팩이 같이 있습니다.

```bash
sudo apt-get install -y python3.11-venv git     # 없으면
sudo mkdir -p /opt/t2 && sudo chown "$USER" /opt/t2
```

```bash
git clone https://github.com/minseo218/t2 /opt/t2/src
```

> **지금은 비공개 저장소입니다.** 인증이 필요합니다 — `gh auth login` 뒤
> `gh repo clone minseo218/t2 /opt/t2/src` 가 제일 간단합니다. 바깥으로 못 나가는
> 서버면 tar 로 떠서 넣으세요(§8). 공개 뒤에는 위 줄이 그대로 됩니다.

```bash
python3.11 -m venv /opt/t2/venv
/opt/t2/venv/bin/pip install /opt/t2/src      # 엔진. 복사본이 깔립니다
ln -s /opt/t2/src/packs /opt/t2/packs         # 팩. 원본을 가리킵니다
```

엔진은 **복사본**이고 팩은 **링크**입니다. 그래서 `git pull` 하면 팩만 바뀌고
엔진은 그대로입니다 — 판정 규칙이 모르는 새에 바뀌지 않습니다(§7).

```bash
echo 'export PATH=/opt/t2/venv/bin:$PATH' >> ~/.bashrc
echo 'export T2_PACKS=/opt/t2/packs'      >> ~/.bashrc
source ~/.bashrc
t2 --version
```

> 배포명은 `t2kb`, 명령은 `t2`입니다. PyPI의 `t2`는 이미 다른 패키지가 쓰고 있습니다.
> PyPI에 올라간 뒤에는 `pip install t2kb` 로 엔진만 따로 받을 수 있습니다 —
> **그래도 팩은 따로 받아야 합니다**(§0).

## 3. 첫 동작 확인 — 서버를 건드리기 전에

딸려온 예시로 먼저 봅니다. 수집이 틀렸는지 판정이 틀렸는지 섞이면 못 고칩니다.

```bash
t2 judge --env /opt/t2/src/examples/demo/known.yaml
```

`Known — 알려진 문제입니다`가 나와야 합니다. 셋 다 봐 두면 좋습니다 —
`known.yaml`, `possible.yaml`, `unknown.yaml`이 각각 다른 판정을 냅니다.

여기까지 되면 **엔진과 팩은 정상**입니다. 이제 진짜 서버를 봅니다.

```bash
t2 collect --out /tmp/env.yaml
t2 judge --env /tmp/env.yaml
```

`t2 collect`는 맨 위에 **못 뜬 것**을 먼저 알려줍니다. 처음에는 대개 여기가
핵심입니다.

```
수집 — 구성 요소 1개, 로그 0개, 못 뜬 것 14개
  dmesg 로그: 명령이 없습니다 — journalctl
  nvidia-driver 버전: 명령이 없습니다 — nvidia-smi
```

**빈 채로 조용히 Unknown이 나오지 않습니다.** 못 뜬 것은 `env.yaml` 맨 위에도
주석으로 남습니다.

### GPU가 없는 서버라면

GPU 팩은 아무것도 못 뜹니다. **고장이 아닙니다** — 없는 명령은 못 뜬 것으로
적히고 나머지는 계속 뜹니다.

```
수집 — 구성 요소 3개, 로그 1개, 못 뜬 것 11개
  nvidia-driver 버전: 명령이 없습니다 — nvidia-smi
```

다만 **`t2 scan`은 여기서 쓸 게 못 됩니다.** 두 가지 이유입니다.

하나, `linux` 레코드는 전부 시그니처로 갈립니다. 버전 범위로 갈리는 리눅스
레코드가 없어서, 버전만 보는 `scan`은 아예 볼 게 없습니다.

둘, GPU 팩이 섞여 있으면 **없는 부품을 "확인 못 함"으로 셉니다.**

```
점검 — 레코드 907건 중 207건을 봤고 207건이 걸립니다.
확인 못 함 206건 — 수집부터 고칩니다
  nvidia-driver 버전이 수집되지 않았습니다   (567건)
종료 코드: 2
```

t2는 **"이 서버에 없는 부품"과 "있는데 못 떴다"를 아직 구별하지 않습니다.**
GPU가 꽂힐 일이 없는 서버라면 팩을 갈라 둡니다 — `--pack`은 `collect`에만
있어서 디렉터리로 가릅니다.

```bash
mkdir -p /opt/t2/packs-linux
ln -s /opt/t2/packs/linux /opt/t2/packs-linux/linux
t2 scan --env /tmp/env.yaml --packs /opt/t2/packs-linux
```

```
점검 — 레코드 131건 중 0건을 봤고 0건이 걸립니다.
종료 코드: 0
```

**`t2 judge`는 그냥 리눅스에서도 제 일을 합니다.** 커널 로그에 아는 줄이 있으면
잡습니다. 진짜로 잡는지 보려면 OOM을 일부러 한 번 내 봅니다.

```bash
sudo systemd-run --scope -p MemoryMax=64M -p MemorySwapMax=0 bash -c 'tail /dev/zero'
```

cgroup 안에서만 죽습니다. 서버 전체 메모리는 건드리지 않고, 들어와 있는 SSH도
안 끊깁니다. 바로 수집해서 판정합니다 — `journalctl -k`는 한 시간치만 받으므로
미루지 마세요.

```bash
t2 collect --pack linux --out /tmp/oom.yaml
t2 judge --env /tmp/oom.yaml
```

```
Known — 알려진 문제입니다
레코드 131건과 대조했습니다.

  [높음] LNX-0001   (판정 축: signature)
    시그니처 일치: Memory cgroup out of memory: Killed process (journal 기준)
```

여기까지 나오면 **수집부터 판정까지 한 줄로 확인된 것**입니다.

> cgroup 한계로 죽으면 커널이 머리말을 바꿔 답니다 — 전역 OOM은
> `Out of memory:`, cgroup은 `Memory cgroup out of memory:`
> (`mm/oom_kill.c`). 레코드는 둘 다 적어 두었습니다.

conntrack 포화, SYN 백로그, file-max도 레코드가 있지만 **일부러 내지 마세요.**
들어와 있는 연결이 끊기거나 서버가 먹힙니다.

## 4. 수집이 막히는 자리

### 로그 — `dmesg_restrict`

대부분의 배포판이 `kernel.dmesg_restrict=1`입니다. 그러면 `CAP_SYSLOG` 없이
`dmesg`가 막힙니다. 팩은 이걸 알고 `journalctl -k`로 갈아탑니다 — 같은 커널
줄을 줍니다. 둘 다 막히면 셋 중 하나로 풉니다.

```bash
sudo usermod -aG systemd-journal "$USER"      # 1. 그룹 (재로그인 필요)
sudo setcap cap_syslog+ep "$(readlink -f "$(command -v dmesg)")"   # 2. 능력만
sudo -E t2 collect --out /tmp/env.yaml        # 3. sudo (-E 로 T2_PACKS 유지)
```

1번을 권합니다. 2·3번은 더 많은 권한을 줍니다.

### 팩을 골라서

기본은 팩을 전부 돕니다. `vllm` 팩은 `kubectl`을 부르므로, 쿠버네티스가 없는
서버에서는 빼는 게 깔끔합니다.

```bash
t2 collect --pack linux --pack nvidia-gpu --out /tmp/env.yaml
```

### 지표 — 장비를 직접 안 봅니다

NVML 이나 드라이버를 우리가 부르지 않습니다. 이미 도는 모니터링이 내놓은
글을 읽습니다 — `t2 judge` 는 파일로 받고, 판정 서버는 받거나(`POST
/metrics`) 읽으러 갑니다(`t2 serve --scrape`). dcgm-exporter가 있으면,

```bash
curl -s localhost:9400/metrics > /tmp/dcgm.txt
t2 collect --metrics dcgm=/tmp/dcgm.txt --out /tmp/env.yaml
```

받은 글을 오래 들고 있다가 읽으면 그만큼 어긋납니다. **뜨고 바로 읽으세요** —
`at`은 측정한 때가 아니라 읽은 때입니다.

## 5. 두 가지 쓰임

### `t2 judge` — 장애가 난 뒤

지금 난 일이 알려진 문제인지 봅니다. 로그와 지표를 같이 봅니다.

| 종료 코드 | |
|---|---|
| `0` | 판정이 났습니다 (Known / Possible / Unknown) |
| `2` | **판정 보류.** 자료가 모자랍니다 — 무엇이 필요한지 같이 나옵니다 |

#### 기계가 읽을 때 — `--json`

에이전트가 떠서 어딘가로 보내려면 `--json`을 줍니다. **사람 글이 한 줄도 안
섞입니다** — 섞이면 파이프 건너편에서 파싱이 깨집니다.

```bash
t2 judge --env /tmp/env.yaml --json
```

```json
{
  "schema": 1,
  "verdict": "known",
  "records": 131,
  "collected_at": "2026-11-16T10:00:30Z",
  "resource": { "host.name": "app-01" },
  "stale": [],
  "evidence": [
    {
      "record_id": "LNX-0001",
      "title": "OOM Killer가 프로세스를 종료했습니다",
      "severity": "high",
      "action": "죽은 프로세스와 total-vm을 먼저 봅니다. ...",
      "axes": ["signature"],
      "states": { "signature": "satisfied" },
      "observed": [{ "line": "... Memory cgroup out of memory: Killed process 4821 (tail) ..." }]
    }
  ],
  "context": [],
  "needs": [],
  "problems": []
}
```

**판정도 종료 코드도 사람 출력과 같습니다.** 출력 방식이 게이트를 바꾸면 CI가 본
결과와 사람이 본 결과가 갈립니다.

담기는 내용이 사람 출력과 세 군데 다릅니다.

- **접지 않습니다.** `--all`로 갈리던 `context`가 항상 전부 실립니다. 접는 건 보는
  쪽이 정할 일입니다.
- **제목이 같이 갑니다.** 받는 쪽에 팩이 없어도 읽힙니다.
- **`schema`가 붙습니다.** 보내는 쪽과 받는 쪽의 판올림은 어긋나기 마련이라,
  받는 쪽이 모양을 보고 갈라질 수 있어야 합니다.

`stale`은 **판정이 무엇이든** 실립니다. 수집이 멎은 걸 Known일 때 빼면, 제일
조용해야 할 때 제일 조용해집니다.

`observed`는 **가리기 전 원본 줄**입니다. 호스트명과 IP가 들어 있습니다. 서버
밖으로 보낸다면 지우고 판정하세요.

```bash
t2 redact --env /tmp/env.yaml --out /tmp/env.clean.yaml
t2 judge --env /tmp/env.clean.yaml --json
```

### `t2 scan` — 장애가 나기 전

이 환경이 지금 걸리는 게 있는지 봅니다. 버전만 봐도 돌아서 배포 게이트에 씁니다.

```bash
t2 scan --env /tmp/env.yaml
t2 scan --target nvidia-driver=550.90          # 올릴 버전을 미리
t2 scan --env /tmp/env.yaml --state /var/lib/t2/last.json   # 매일: 달라진 것만
```

| 종료 코드 | |
|---|---|
| `0` | 걸리는 게 없습니다 |
| `1` | **걸립니다.** 게이트가 이걸 보고 막습니다 |
| `2` | 확인 못 했습니다 — 수집부터 고칩니다 |

`1`은 `verified` 레코드로만 납니다. 아직 못 믿는 초안으로 남의 배포를 막지
않습니다. 화면에는 같이 보여줍니다.

### 매일 돌리려면

데몬이 없으므로 cron이나 systemd timer를 씁니다. `--state`를 주면 **달라진
것만** 말하고, 같으면 아무 말도 안 합니다.

```cron
17 7 * * * /opt/t2/venv/bin/t2 scan --env /tmp/env.yaml --state /var/lib/t2/last.json
```

**버튼을 누를 때 수집하게 만들지 마세요.** 이유는 두 가지입니다.

하나, 장애 난 서버는 멀쩡하지 않습니다. OOM이라 메모리가 없는데 그때 파이썬을
띄웁니다. soft lockup이면 `dmesg`가 안 돌아옵니다. **수집해야 할 바로 그 상황이
수집을 막습니다.**

둘, 그때는 로그가 이미 없을 수 있습니다. 팩이 부르는 건 `journalctl -k --since
-1h` — **한 시간치**입니다. dmesg 링버퍼는 더 짧아서 바쁜 서버면 몇 분이면
밀립니다. 사람이 알아채는 시점은 장애 시점보다 한참 뒤입니다. 새벽에 난 OOM을
아침에 떠 봐야 **그 줄이 없습니다.** 그때 나오는 답이 `Unknown — 걸리는 레코드가
없습니다`이고, 그건 괜찮다는 뜻이 아닙니다.

그렇다고 5분마다 통째로 뜨는 것도 답이 아닙니다. 팩이 부르는 창이 한 시간이라
**맞는 주기가 없습니다** — 더 자주 뜨면 같은 줄을 열두 번 보내고, 덜 자주 뜨면
줄을 잃습니다. 창을 뜨는 방식으로는 어떤 숫자를 넣어도 틀립니다.

그래서 줄은 **뜨지 말고 받습니다**(§6).

## 6. 판정 서버 — 받아서 모읍니다

여기까지는 명령 하나로 끝나는 쓰임입니다. 볼 서버가 여러 대가 되면 **판정하는
쪽을 하나** 세우는 편이 낫습니다. 그래도 수집은 안 합니다.

```
장애 서버    t2 collect --standing     하루 한 번, 서버가 멀쩡할 때
             로그 에이전트              이미 깔려 있는 것
                   │
                   ▼
T2 서버      t2 serve                  받아서 판정하고 모읍니다
```

**장애 시점에 장애 난 서버에서 돌아야 하는 T2 코드가 없습니다.** 위에 적은 두
가지가 그대로 설계가 된 것입니다 — 줄은 이미 딴 길로 나가고 있고, 그 줄을
해석할 버전은 장애 중에 안 바뀌니 미리 떠 둡니다.

### 띄우기

```bash
sudo ./deploy/install.sh server --bind 0.0.0.0
```

유닛까지 만들고 띄우고 `/health` 로 확인까지 합니다. 손으로 하려면:

```bash
t2 serve --packs /opt/t2/packs --db /var/lib/t2/server.db
```

기본은 `127.0.0.1:8420` 입니다. **인증이 없습니다.** 바깥에 열려면 앞에 뭔가
세우고 `--bind` 를 일부러 적으세요. 열어 두면 아무나 발생 기록을 넣을 수 있고,
발생 기록은 장애 보고의 근거가 됩니다.

### 상시 사실 올리기 — 하루 한 번

```cron
17 7 * * * /opt/t2/venv/bin/t2 collect --standing --out /tmp/standing.yaml && curl -sfT /tmp/standing.yaml http://t2:8420/standing/$(hostname)
```

`--standing` 은 **로그를 뺍니다.** 버전과 하드웨어만 올라가서 열 줄쯤 됩니다.
통짜 `env.yaml` 을 올려도 서버가 로그를 버리지만, 그러면 제일 민감한 글이
한 벌 더 돌아다니게 됩니다.

올라온 적 없는 호스트는 화면에 **"올라온 적 없음"** 으로 뜹니다. 그 호스트에서는
버전 축 레코드가 답에 안 쓰입니다 — 목록에서 빼 버리면 절반만 보고 있다는 걸
숨기게 되어서 일부러 보여줍니다.

### 줄 보내기

```bash
journalctl -k -f -o short-iso | t2 send --server http://t2:8420 --host $(hostname) --source dmesg
```

모아서 보냅니다 — 50줄이 쌓이거나 2초 조용하면 비웁니다. 장애 때 폭주하는데
줄마다 요청을 내면 보내는 쪽이 먼저 무너집니다.

**`--source` 가 레코드의 `source` 와 맞아야 합니다.** 레코드가 `dmesg` 라고 적어
두었으면 `journal` 로 보낸 줄에는 안 걸립니다. 같은 줄이 양쪽으로 나오는 장애는
레코드가 두 소스를 다 적어 두어야 합니다.

#### 이미 도는 수집기로 보내기

`t2 send` 를 안 깔고 Fluent Bit, Fluentd, Filebeat, Promtail, Vector 로 보내도
됩니다. **표준 수집기는 레코드 배열만 던지므로**, `host` 와 `source` 를 주소에
적습니다.

```
POST /lines?host=t2-node&source=dmesg
[{"MESSAGE": "...", "date": 1767225600.0}, ...]
```

- 본문은 **배열이어도, 객체여도** 됩니다. 객체에 적힌 `host`/`source` 가 주소보다
  이깁니다 — 한 수집기가 여러 호스트의 줄을 모아 보낼 수 있어서입니다.
- 줄은 `line`, `message`, `MESSAGE`, `msg`, `log` 중 **먼저 나오는 이름**으로
  찾습니다. 시각은 `at`, `date`, `time`, `timestamp`, `@timestamp`,
  `__REALTIME_TIMESTAMP` 입니다. 이름을 맞추라고 하면 수집기마다 변환 규칙을
  하나씩 더 쓰게 되고, 그 규칙이 틀리면 줄이 **조용히** 버려집니다.
- 시각이 숫자로 오면 자릿수로 단위를 가립니다 — 초, 밀리초, 마이크로초.
  journald 는 마이크로초, Fluent Bit 은 초로 적습니다.

표본은 [`deploy/node/fluent-bit.conf`](../deploy/node/fluent-bit.conf) 와
[`deploy/node/vector.toml`](../deploy/node/vector.toml) 에 있습니다. **둘 중
하나만** 띄우세요. 어떤 수집기가 붙는지는 [붙는 수집기](collectors.md) 에
모아 두었습니다.

**줄을 `journalctl -k` 로 떠도 소스 이름은 `dmesg`** 입니다. 둘은 같은 커널
링버퍼라, 뜨는 명령이 아니라 **무엇을 읽었는지**로 이름을 붙입니다. 수집 쪽도
같은 규칙입니다 — `dmesg` 가 막히면 `journalctl -k` 로 갈아타면서 소스 이름은
`dmesg` 로 둡니다. 지금 레코드는 `dmesg` 가 642 건, `journal` 은 LNX-0001 한
건뿐이라, `journal` 로 보내면 걸릴 게 거의 없습니다.

받는 쪽이 하는 일은 이것뿐입니다.

```
줄 하나  →  마스크  →  레코드와 대조  →  안 걸림: 버립니다
                                      걸림  : 상시 사실과 합쳐 판정하고 남깁니다
```

**안 걸린 줄은 안 남습니다.** 그래서 `server.db` 에 들어 있는 줄은 전부 공개된
레코드의 시그니처에 걸린 것들입니다. 한 시간치 `dmesg` 를 통째로 들고 있는
것과는 보안 심사에서 설명이 다릅니다.

### 지표 — 두 가지 길

**노드에 아무것도 안 깔고 싶으면 서버가 읽으러 갑니다.**

```bash
sudo ./deploy/install.sh server --bind 0.0.0.0 --scrape /etc/t2/scrape-targets.yaml
```

손으로 띄울 때는 이렇습니다.

```bash
t2 serve --bind 0.0.0.0 --scrape /etc/t2/scrape-targets.yaml
```

```yaml
schema: 1
every: 60
targets:
  - url: http://172.31.2.37:9400/metrics
    host: gpu-node-1
    source: dcgm
```

프로메테우스가 긁는 것과 같은 방향입니다. 노드에는 이미 도는 표준
exporter(dcgm-exporter, node-exporter, …)만 있으면 되고, **보내 주는 쪽을
우리가 만들 필요가 없습니다** — 만들면 그게 곧 에이전트라, 깔아야 하고
올려야 하고 버전이 갈립니다. 보기는 `application/openmetrics-text` 를 먼저
달라고 하고, 안 주면 프로메테우스 텍스트로 받습니다.

대신 **판정 서버에서 노드의 :9400 으로 들어갈 수 있어야** 합니다. 방화벽이
한쪽만 열리는 망이면 아래 보내는 길을 쓰세요.

표본은 [`deploy/scrape-targets.yaml`](../deploy/scrape-targets.yaml),
수집기 쪽은 [`deploy/k8s/exporters.yaml`](../deploy/k8s/exporters.yaml) 에
있습니다.

**이미 보내 주는 게 있으면 보내도 됩니다.**

```bash
curl -s http://node:9400/metrics \
  | curl -sfXPOST --data-binary @- "http://t2:8420/metrics?host=$(hostname)&source=dcgm"
```

받은 글 그대로 보냅니다. 한 번 더 감싸게 하면 보내는 쪽이 일을 더 합니다.
들어와서 하는 일은 긁어 온 것과 **같습니다** — 길만 둘입니다.

못 긁은 곳은 서버 로그에 한 줄 찍고 넘어갑니다. 같은 사유가 이어지는 동안은
한 번만 찍습니다 — 1분마다 도는 것이 하루 종일 안 되면 1440줄이 됩니다.

**걸린 것을 두 자리로 갈라 놓습니다.** 레코드의 `kind` 가 정합니다.

```
gauge     스스로 풀립니다   → 발생 기록. 온도 여유가 돌아오면 안 쌓입니다
latched   누가 손대야 풀림  → 점검 칸. 덮어쓰기만 합니다
```

안 가르면 ECC 가 꺼져 있는 호스트가 스크랩마다 한 건씩 쌓여서, 15초 주기면
하루에 5760건이 됩니다. 그건 5760번 일어난 게 아니라 **하루 종일 그랬던**
것입니다.

여기가 수치 축이 시그니처와 갈리는 자리이기도 합니다. **게이지는 끝을 봅니다** —
조건이 풀리면 더 안 쌓이니 저절로 조용해집니다. 로그 줄은 "꺼짐" 이 없어서
그게 안 됩니다.

### 화면

```
http://t2:8420/        사람이 보는 한 장
http://t2:8420/episodes  발생 기록을 JSON 으로
http://t2:8420/findings  점검 칸을 JSON 으로
```

(레코드, 호스트, 장치)로 묶어서 **처음·마지막·건수**를 보여줍니다. 같은 레코드도
장치가 다르면 다른 줄입니다 — GPU 3번과 5번이 둘 다 Xid 48이면 조치할 카드가
둘입니다.

맨 위에 **깔려 있는 팩**이 전부 보입니다. 레코드가 0건인 팩도 숨기지 않습니다 —
안 깔린 것과 아직 아는 게 없는 것은 다릅니다.

줄은 엔진이 내린 **판정별로 따로** 쌓입니다. `아는 문제` 는 검증된 레코드에 그대로
걸린 것이고, `가능성` 은 걸리긴 했는데 레코드가 아직 초안인 것입니다. 한 표에 섞으면
초안에 걸린 `심각` 한 건이 검증된 `높음` 위로 올라옵니다.

좁혀 보려면 주소에 적습니다. 서버는 아무것도 기억하지 않아서, 화면을 그대로 복사해
넘기면 상대도 같은 화면을 봅니다.

```
http://t2:8420/?host=gpu-07              그 장비만
http://t2:8420/?pack=nvidia-gpu          그 팩만
http://t2:8420/?verdict=known            아는 문제만
```

호스트 목록은 **좁히기 전 전체**로 셉니다. 팩 하나로 좁혀 둔 채 목록까지 같이
좁히면 다른 팩에서 걸린 장비가 멀쩡해 보입니다.

한 줄의 `근거` 를 펴면 네 가지가 나옵니다.

- **언제** — 건건이 몇 시 몇 분 몇 초였는지. 2건 이상이면 시간에 따른 건수를
  같이 그립니다. 처음·마지막 두 칸만으로는 1분 안에 두 번 난 것과 열 시간에
  걸쳐 두 번 난 것이 똑같이 적힙니다.
- **전에도** — 이 레코드가 지금까지 몇 건, 몇 대에서 났는지. 한 대만 그러면 그
  장비 문제고 여러 대면 드라이버나 설정 쪽이라 조치가 갈립니다. 허브가 받기
  시작한 뒤의 기록만 봅니다.
- **왜 걸렸나** — 레코드가 보고 있는 시그니처와 수치 조건 그대로.
- **조치와 출처** — 레코드에 적힌 것만. 안 적혀 있으면 비워 둡니다.

걸린 게 없으면 **`감지 안됨`** 이라고 적고, 몇 건과 대조해서 안 걸린 건지를 같이
적습니다. 좁혀 둔 상태면 그 사실도 적습니다 — 좁혀 놓고 0건이라고만 하면 거짓말이
됩니다.

바깥에서 아무것도 받아오지 않습니다. CSS도 글꼴도 안에 있고, 자바스크립트가
없습니다. 좁히는 건 링크, 근거를 펴는 건 `<details>` 가 합니다. 레코드의 출처
주소는 **글로만** 적습니다 — 폐쇄망에서 눌러도 안 열리니 링크로 두면 화면이
깨진 것으로 읽힙니다.

### 끝났다는 표시가 없습니다

`진행중` 과 `조용함 23분` 만 있고 **`해소` 가 없습니다.** 줄이 안 들어오는 건

- 끝난 것일 수도 있고,
- 로그 길이 끊긴 것일 수도 있고,
- journald 가 폭주를 억제하고 있는 것일 수도 있습니다.

마지막이 고약합니다. journald 는 기본으로 **30초에 10000줄**까지만 받고 넘으면
버립니다(서비스 단위). 즉 **장애가 심할수록 조용해집니다.** 침묵을 해소로 읽으면
제일 큰 장애에서 제일 먼저 틀립니다.

그래서 T2 는 **마지막 줄이 언제였는지**까지만 답합니다. 끝났다는 선언은 담당자가
자기 시스템에서 합니다. 화면에 버튼이 없는 것도 같은 이유입니다.

### 알림을 보내지 않습니다

T2 가 알림을 보내기 시작하면 모니터링이 됩니다. 이미 뜬 알람에 **얹는** 쪽이
맞습니다 — `/episodes` 나 `t2 judge --json` 을 읽어서 "이건 LNX-0001, 조치는
이것, 근거는 여기"를 알람에 붙이세요.

## 7. 팩 갱신

레코드는 저장소 쪽 배치가 매일 갱신합니다(`.github/workflows/refresh.yml`).
서버는 받아 가기만 하면 됩니다.

```bash
git -C /opt/t2/src pull --ff-only
```

**엔진은 같이 안 올라갑니다.** 팩만 당겨도 새 레코드가 바로 붙습니다 —
엔진과 팩을 나눈 이유가 이것입니다.

## 8. 폐쇄망

판정은 바깥을 안 봅니다. 바깥이 필요한 건 두 가지뿐이고, 둘 다 **서버 밖**에서
합니다.

| | 어디서 |
|---|---|
| 레코드 받아오기 (`t2 ingest`) | 저장소 배치 |
| 원문 대조 (`t2 verify --online`) | CI |

서버에서는 받은 팩을 읽기만 합니다. 반입은 파일 복사로 끝납니다.

```bash
tar czf packs.tgz -C /opt/t2/src packs      # 바깥에서
tar xzf packs.tgz -C /opt/t2                # 안에서
```

로그를 바깥으로 들고 나가야 하면 먼저 지웁니다.

```bash
t2 redact --env /tmp/env.yaml --out /tmp/env.clean.yaml
```

무엇을 지웠는지 세어서 보고합니다. **보내기 전에 한 번 보세요.**

## 9. 안 되는 것

- **원격 수집이 없습니다.** 뜨는 건 그 서버에서만 됩니다. 판정 서버는 받기만 합니다.
- **알림을 보내지 않습니다.** 이미 뜬 알람에 얹는 쪽입니다(§6).
- **끝났다고 표시하지 않습니다.** 마지막 줄이 언제였는지까지입니다(§6).
- **명령만 쓰면 저장소가 없습니다.** `--state`가 남기는 JSON 한 장이 전부입니다.
  판정 서버를 세우면 sqlite 파일 하나가 생기고, 거기 들어가는 건 레코드에
  걸린 줄뿐입니다.
- **점검 칸은 닫히지 않습니다.** 조건이 풀려도 적어 둔 것이 저절로 지워지지
  않습니다. 마지막 확인 시각만 멈춥니다 — 스스로 안 풀리는 조건이라 적어 둔
  것이니, 사라지면 그게 더 이상합니다.
