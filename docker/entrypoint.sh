#!/bin/sh
set -eu

CRON_SCHEDULE="${CRON_SCHEDULE:-30 0 * * *}"
RUN_ON_START="${RUN_ON_START:-false}"

mkdir -p /app/artifacts /data

if [ "$RUN_ON_START" = "true" ]; then
  echo "[docker] running task once on container start"
  cd /app
  python -m app.notify_run || true
fi

# cron 不会把容器的环境变量传给作业（作业里只剩 HOME、LOGNAME、PATH、PWD、SHELL），
# 因此需要把应用用到的变量以 NAME=value 的形式写进 crontab，否则定时任务会缺少
# DOUYIN_COOKIE / TASK_CONFIG / ARTIFACTS_DIR / PLAYWRIGHT_BROWSERS_PATH 而必然失败。
# PLAYWRIGHT_BROWSERS_PATH 在镜像里是 ENV（/ms-playwright），默认值必须与 Dockerfile 保持一致。
#
# 关于引号和 %：环境区（SHELL=/PATH=/NAME=value 这些行）的值由 cron 按字面量读取，
# 「% 表示换行」只对作业行的命令段生效，所以这里不要再给值加引号、也不要转义 %，
# 否则 JSON 模板、带引号的请求头这类值会被改坏。只需要去掉换行，避免把 crontab 拆行。
ENV_NAMES="TZ TASK_CONFIG ARTIFACTS_DIR DOUYIN_COOKIE DOUYIN_STORAGE_STATE HEADLESS TRACE BROWSER_PATH PLAYWRIGHT_BROWSERS_PATH DINGTALK_WEBHOOK DINGTALK_SECRET WEBHOOK_URL WEBHOOK_HEADERS WEBHOOK_TEMPLATE SERVERCHAN3_SENDKEY RUN_RETRIES RUN_RETRY_DELAY_SECONDS SEARCH_BOX_FIRST_WAIT_MS"

{
  printf '%s\n' 'SHELL=/bin/sh'
  printf '%s\n' 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
  for name in $ENV_NAMES; do
    eval "value=\${$name:-}"
    [ -n "$value" ] || continue
    value=$(printf '%s' "$value" | tr -d '\r\n')
    printf '%s=%s\n' "$name" "$value"
  done
  printf '%s\n' "${CRON_SCHEDULE} root cd /app && /usr/local/bin/python -m app.notify_run >> /proc/1/fd/1 2>> /proc/1/fd/2"
} > /etc/cron.d/douyin-auto-fire

chmod 0644 /etc/cron.d/douyin-auto-fire
# cron 只接受 root 拥有的 crontab 文件；如果文件是被 docker cp 带进来的、属主不是
# root，cron 会整份静默忽略——文件内容完全正确也一个作业都不跑。
chown root:root /etc/cron.d/douyin-auto-fire

printf '[docker] cron schedule: %s\n' "$CRON_SCHEDULE"
printf '[docker] timezone: %s\n' "${TZ:-Asia/Shanghai}"

exec cron -f
