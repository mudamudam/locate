#!/bin/bash
LOGFILE="/var/log/s7-locate-watchdog.log"

log_msg() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') - $1" >> $LOGFILE
}

log_msg "看门狗启动，开始监控 s7-locate.service"

while true; do
    if systemctl is-active --quiet s7-locate.service; then
        log_msg "s7-locate.service 运行正常"
    else
        log_msg "警告: s7-locate.service 已停止，正在尝试重启..."
        systemctl start s7-locate.service
        sleep 2
        if systemctl is-active --quiet s7-locate.service; then
            log_msg "s7-locate.service 重启成功"
        else
            log_msg "错误: s7-locate.service 重启失败，请手动检查"
        fi
    fi
    sleep 120
done
