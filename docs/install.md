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

T2는 상주하지 않습니다. 에이전트도, 열어 두는 포트도 없습니다. 부를 때 떠서
명령 몇 개를 돌리고 죽습니다.

## 2. 설치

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
> 서버면 tar 로 떠서 넣으세요(§7). 공개 뒤에는 위 줄이 그대로 됩니다.

```bash
python3.11 -m venv /opt/t2/venv
/opt/t2/venv/bin/pip install /opt/t2/src      # 엔진. 복사본이 깔립니다
ln -s /opt/t2/src/packs /opt/t2/packs         # 팩. 원본을 가리킵니다
```

엔진은 **복사본**이고 팩은 **링크**입니다. 그래서 `git pull` 하면 팩만 바뀌고
엔진은 그대로입니다 — 판정 규칙이 모르는 새에 바뀌지 않습니다(§6).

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

### 지표 — 우리가 긁지 않습니다

이미 도는 모니터링이 내놓은 글을 **받아** 읽습니다. dcgm-exporter가 있으면,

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

에이전트처럼 쓰려면 수집과 판정을 묶습니다. 데몬은 여전히 필요 없습니다.

```cron
*/5 * * * * /opt/t2/venv/bin/t2 collect --pack linux --out /var/lib/t2/env.yaml && /opt/t2/venv/bin/t2 judge --env /var/lib/t2/env.yaml --json > /var/lib/t2/judge.json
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

## 6. 팩 갱신

레코드는 저장소 쪽 배치가 매일 갱신합니다(`.github/workflows/refresh.yml`).
서버는 받아 가기만 하면 됩니다.

```bash
git -C /opt/t2/src pull --ff-only
```

**엔진은 같이 안 올라갑니다.** 팩만 당겨도 새 레코드가 바로 붙습니다 —
엔진과 팩을 나눈 이유가 이것입니다.

## 7. 폐쇄망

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

## 8. 안 되는 것

- **상주하며 감시하지 않습니다.** 부를 때만 봅니다. 알림은 cron이 보냅니다.
- **원격 수집이 없습니다.** 볼 서버마다 깝니다.
- **DB도 저장소도 없습니다.** `--state`가 남기는 JSON 한 장이 전부입니다.
