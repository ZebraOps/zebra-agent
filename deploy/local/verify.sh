#!/usr/bin/env bash
# 本地栈体检 + 自愈：WSL/Docker 重启后端口转发常「假活」，这个脚本能自己发现并修好
# 用法：bash deploy/local/verify.sh          # 只检查
#       bash deploy/local/verify.sh --fix    # 检查并自动修复
set -uo pipefail

ROOT=${ZEBRAOPS_ROOT:-F:/code/zebraops}
AGENT=${ZEBRAAGENT_ROOT:-F:/code/ZebraAgent}
FIX=0; [ "${1:-}" = "--fix" ] && FIX=1
FAIL=0

probe() { curl -s -o /dev/null -w "%{http_code}" --max-time 6 "http://127.0.0.1:$1$2" 2>/dev/null; }

# 端口:容器名:探活路径:期望码
CONTAINERS=(
  "5432:zebra-pg:/:x"          # PG 无 HTTP，单独用 psql 探
  "9080:zebra-jenkins:/login:200"
  "5000:zebra-registry:/v2/:200"
  "4121:zebra-gateway:/health:200"
  "4123:zebra-cicd:/docs:200"
)

check_pg() {
  set -a; . "$AGENT/deploy/local/stack.env"; set +a
  "$ROOT/.venv-rbac/Scripts/python.exe" - <<'PY'
import psycopg2, os, sys
try:
    psycopg2.connect(host="127.0.0.1", port=5432, user=os.environ["PG_USER"],
                     password=os.environ["PG_PASSWORD"], dbname="postgres", connect_timeout=5).close()
    print("OK")
except Exception as e:
    print("FAIL", type(e).__name__)
PY
}

echo "== 宿主端口探活 =="
for row in "${CONTAINERS[@]}"; do
  IFS=: read -r port name path want <<<"$row"
  if [ "$name" = "zebra-pg" ]; then
    r=$(check_pg)
    if [ "${r%% *}" = "OK" ]; then echo "  [ok]   $port $name"; else
      echo "  [FAIL] $port $name (${r})"; FAIL=1
      if [ $FIX = 1 ]; then docker restart "$name" >/dev/null && echo "         → 已重启 $name"; sleep 8; fi
    fi
    continue
  fi
  code=$(probe "$port" "$path")
  if [ "$code" = "$want" ]; then echo "  [ok]   $port $name ($code)"
  else
    echo "  [FAIL] $port $name (got '$code', want $want)"; FAIL=1
    if [ $FIX = 1 ]; then docker restart "$name" >/dev/null && echo "         → 已重启 $name"; sleep 6; fi
  fi
done

echo "== Python 服务（本机进程）=="
for pair in "4122:rbac:RBAC" "4124:rag:RAG"; do
  IFS=: read -r port key label <<<"$pair"
  code=$(probe "$port" "/docs")
  if [ "$code" = "200" ]; then echo "  [ok]   $port $label"; else
    echo "  [FAIL] $port $label (got '$code')"; FAIL=1
    if [ $FIX = 1 ]; then
      pid=$(netstat -ano 2>/dev/null | grep ":$port .*LISTENING" | awk '{print $5}' | head -1)
      [ -n "$pid" ] && powershell -NoProfile -Command "Stop-Process -Id $pid -Force" >/dev/null 2>&1
      nohup bash "$AGENT/deploy/local/run-python.sh" "$key" >"/tmp/zebra-$key.log" 2>&1 &
      echo "         → 已重启 $label（日志 /tmp/zebra-$key.log）"; sleep 20
    fi
  fi
done

echo "== 端到端登录（走前端 vite 代理后的真实路径）=="
TOKEN=$(curl -s --max-time 12 -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin"}' \
  "http://127.0.0.1:4120/rbac/login/access-token" \
  | python -c "import sys,json;print((json.load(sys.stdin).get('data') or {}).get('token',''))" 2>/dev/null)
if [ -n "$TOKEN" ]; then
  echo "  [ok]   登录拿到 token(${#TOKEN} 字符)"
  n=$(curl -s --max-time 12 -H "Authorization: Bearer $TOKEN" \
      "http://127.0.0.1:4121/rbac/users?page=1&page_size=1" | head -c 200)
  echo "  [ok]   带 token 取用户：${n:0:80}"
else
  echo "  [FAIL] 登录失败"; FAIL=1
fi

echo "== 契约与工具目录是否漂移 =="
if python "$AGENT/contracts/check_contracts.py" >/tmp/cc.log 2>&1; then
  echo "  [ok]   契约校验通过"
else
  echo "  [FAIL] 契约校验失败（见 /tmp/cc.log）"; FAIL=1
fi
if python "$AGENT/tools/gen_catalog.py" --check >/tmp/cat.log 2>&1; then
  echo "  [ok]   工具目录与契约一致"
else
  echo "  [FAIL] 工具目录已漂移：重跑 python tools/gen_catalog.py"; FAIL=1
fi

[ $FAIL = 0 ] && echo "== 全部通过 ==" || echo "== 有失败项（加 --fix 可自动修）=="
exit $FAIL
