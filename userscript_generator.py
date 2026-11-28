"""
GeminiQuotaHUD - 油猴脚本生成器 (PRO 官方用量页专属版)
负责生成 userscript/gemini_tracker.user.js：
1. 仅在 https://gemini.google.com/usage 及 https://gemini.google.com/u/*/usage* 运行
2. 提取官方真实「当前用量」与「每周限额」百分比及重置时间 (严密过滤父容器与按区独立提取)
3. 防风控安全定时刷新：5分钟±30秒随机抖动、用户交互避让、断网保护、悬浮小胶囊开关
"""

from pathlib import Path
from config_manager import config_mgr, get_base_dir

USERSCRIPT_DIR = get_base_dir() / "userscript"
USERSCRIPT_FILE = USERSCRIPT_DIR / "gemini_tracker.user.js"

TEMPLATE = r"""// ==UserScript==
// @name         Gemini Web Quota Sync (PRO 官方用量页专属)
// @namespace    https://github.com/gemini-quota-hud
// @version      2.1.0
// @description  自动从 Gemini 官方 /usage 页面提取真实「当前用量」与「每周限额」并安全同步至桌面端 GeminiQuotaHUD
// @author       GeminiQuotaHUD
// @match        https://gemini.google.com/usage*
// @match        https://gemini.google.com/u/*/usage*
// @grant        GM_xmlhttpRequest
// @grant        GM_setValue
// @grant        GM_getValue
// @connect      127.0.0.1
// @run-at       document-end
// ==/UserScript==

(function() {
    'use strict';

    const CONFIG = {
        localApiUrl: 'http://127.0.0.1:__LOCAL_PORT__',
        localToken: '__LOCAL_TOKEN__',
        baseIntervalSeconds: 300, // 5 分钟基准
        jitterSeconds: 30         // ±30 秒随机抖动
    };

    console.log('[GeminiQuotaHUD] 官方用量传感器已就绪，目标网关:', CONFIG.localApiUrl);

    let lastSentHash = "";
    let lastUserActivity = Date.now();
    let nextRefreshTimer = null;
    let badgeEl = null;

    // 监听用户活跃 (近 10 秒内有操作则顺延刷新，避免打扰用户阅读或点击)
    ['mousemove', 'keydown', 'scroll', 'click', 'touchstart'].forEach(evt => {
        window.addEventListener(evt, () => {
            lastUserActivity = Date.now();
        }, { passive: true });
    });

    // -----------------------------------------------------------------
    // 1. 提取页面真实配额数据 (当前用量 + 每周限额)
    // -----------------------------------------------------------------
    function extractUsageData() {
        const bodyText = document.body ? document.body.innerText : "";
        if (!bodyText || (!bodyText.includes("用量") && !bodyText.includes("usage") && !bodyText.includes("Usage") && !bodyText.includes("限额") && !bodyText.includes("limit"))) {
            return null;
        }

        let currentUsagePct = null;
        let currentResetTime = "";
        let weeklyLimitPct = null;
        let weeklyResetTime = "";

        // 策略 1: 遍历 DOM 容器节点 (严格跳过同时包含两者的外层父容器)
        const cards = document.querySelectorAll('div, section, mat-card, article');
        for (const card of cards) {
            const txt = (card.innerText || "").trim();
            if (txt.length > 500) continue; // 跳过过大的全局容器

            const hasCurrent = (txt.includes("当前用量") || txt.includes("Current usage") || txt.includes("current usage"));
            const hasWeekly = (txt.includes("每周限额") || txt.includes("Weekly limit") || txt.includes("weekly limit"));

            // 关键修复: 如果同时包含「当前用量」和「每周限额」，说明是父级外层容器，坚决跳过！
            if (hasCurrent && hasWeekly) {
                continue;
            }

            // 独立匹配「当前用量」子卡片
            if (hasCurrent && currentUsagePct === null) {
                const pctMatch = txt.match(/(\d+(?:\.\d+)?)\s*%/);
                if (pctMatch) currentUsagePct = parseFloat(pctMatch[1]);
                
                const resetMatch = txt.match(/(?:重置时间|重置于|Resets|reset|Reset)\s*[：:]\s*([^\n\r]+)/);
                if (resetMatch) currentResetTime = resetMatch[1].trim();
            }

            // 独立匹配「每周限额」子卡片
            if (hasWeekly && weeklyLimitPct === null) {
                const pctMatch = txt.match(/(\d+(?:\.\d+)?)\s*%/);
                if (pctMatch) weeklyLimitPct = parseFloat(pctMatch[1]);
                
                const resetMatch = txt.match(/(?:重置时间|重置于|Resets|reset|Reset)\s*[：:]\s*([^\n\r]+)/);
                if (resetMatch) weeklyResetTime = resetMatch[1].trim();
            }
        }

        // 策略 2: 兜底逻辑 - 按标题分界切片提取，杜绝混淆
        if (currentUsagePct === null || weeklyLimitPct === null) {
            const idxCurrent = Math.max(bodyText.indexOf("当前用量"), bodyText.indexOf("Current usage"));
            const idxWeekly = Math.max(bodyText.indexOf("每周限额"), bodyText.indexOf("Weekly limit"));

            if (idxCurrent !== -1 && idxWeekly !== -1) {
                let sliceCurrent = "";
                let sliceWeekly = "";
                if (idxCurrent < idxWeekly) {
                    sliceCurrent = bodyText.substring(idxCurrent, idxWeekly);
                    sliceWeekly = bodyText.substring(idxWeekly, idxWeekly + 500);
                } else {
                    sliceWeekly = bodyText.substring(idxWeekly, idxCurrent);
                    sliceCurrent = bodyText.substring(idxCurrent, idxCurrent + 500);
                }

                if (currentUsagePct === null) {
                    const mPct = sliceCurrent.match(/(\d+(?:\.\d+)?)\s*%/);
                    if (mPct) currentUsagePct = parseFloat(mPct[1]);
                    const mReset = sliceCurrent.match(/(?:重置时间|重置于|Resets|reset|Reset)\s*[：:]\s*([^\n\r]+)/);
                    if (mReset && !currentResetTime) currentResetTime = mReset[1].trim();
                }

                if (weeklyLimitPct === null) {
                    const mPct = sliceWeekly.match(/(\d+(?:\.\d+)?)\s*%/);
                    if (mPct) weeklyLimitPct = parseFloat(mPct[1]);
                    const mReset = sliceWeekly.match(/(?:重置时间|重置于|Resets|reset|Reset)\s*[：:]\s*([^\n\r]+)/);
                    if (mReset && !weeklyResetTime) weeklyResetTime = mReset[1].trim();
                }
            }
        }

        if (currentUsagePct !== null || weeklyLimitPct !== null) {
            return {
                current_usage_percent: currentUsagePct !== null ? currentUsagePct : 0.0,
                current_reset_time: currentResetTime || "正常",
                weekly_limit_percent: weeklyLimitPct !== null ? weeklyLimitPct : 0.0,
                weekly_reset_time: weeklyResetTime || "正常",
                timestamp: Date.now() / 1000.0,
                raw_text: bodyText.substring(0, 300)
            };
        }
        return null;
    }

    // -----------------------------------------------------------------
    // 2. 将真实配额推送到本地 127.0.0.1:17890
    // -----------------------------------------------------------------
    function pushToHUD(data) {
        const hash = `${data.current_usage_percent}_${data.current_reset_time}_${data.weekly_limit_percent}_${data.weekly_reset_time}`;
        if (hash === lastSentHash) return;
        lastSentHash = hash; // 立即加锁，防止异步网络在途期间多次重复发送

        GM_xmlhttpRequest({
            method: 'POST',
            url: CONFIG.localApiUrl + '/api/web_quota',
            headers: {
                'Content-Type': 'application/json',
                'X-HUD-Token': CONFIG.localToken
            },
            data: JSON.stringify(data),
            timeout: 5000,
            onload: function(res) {
                if (res.status === 200) {
                    const nowStr = new Date().toLocaleTimeString();
                    console.log(`[GeminiQuotaHUD] ✅ 成功同步官方配额: 当前=${data.current_usage_percent}%, 每周=${data.weekly_limit_percent}%`);
                    updateBadgeStatus(`🟢 已同步到 HUD (${nowStr})`);
                } else {
                    lastSentHash = ""; // 失败允许重试
                    updateBadgeStatus(`⚠️ 上报响应码: ${res.status}`);
                }
            },
            onerror: function() {
                lastSentHash = "";
                updateBadgeStatus(`🔴 HUD 桌面端未开启`);
            }
        });
    }

    // -----------------------------------------------------------------
    // 3. 右下角极简半透明悬浮胶囊标
    // -----------------------------------------------------------------
    function createOrUpdateBadge() {
        if (badgeEl) return;

        badgeEl = document.createElement('div');
        badgeEl.id = 'gemini-quota-hud-badge';
        badgeEl.style.cssText = `
            position: fixed;
            bottom: 24px;
            right: 24px;
            z-index: 2147483647;
            background: rgba(15, 23, 42, 0.90);
            border: 1px solid rgba(255, 255, 255, 0.18);
            backdrop-filter: blur(8px);
            border-radius: 24px;
            padding: 8px 16px;
            color: #f8fafc;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            font-size: 12px;
            box-shadow: 0 4px 16px rgba(0,0,0,0.35);
            display: flex;
            align-items: center;
            gap: 12px;
            user-select: none;
        `;

        const statusSpan = document.createElement('span');
        statusSpan.id = 'hud-sync-status';
        statusSpan.innerText = '⏳ 正在读取配额...';

        const btnToggle = document.createElement('button');
        btnToggle.id = 'hud-refresh-toggle';
        btnToggle.style.cssText = `
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.2);
            color: #38bdf8;
            border-radius: 14px;
            padding: 3px 10px;
            font-size: 11px;
            cursor: pointer;
            font-weight: 500;
        `;

        const isAuto = GM_getValue('hud_auto_refresh', true);
        btnToggle.innerText = isAuto ? '自动刷新: 开 (5分)' : '自动刷新: 关';
        btnToggle.onclick = () => {
            const current = GM_getValue('hud_auto_refresh', true);
            const nextVal = !current;
            GM_setValue('hud_auto_refresh', nextVal);
            btnToggle.innerText = nextVal ? '自动刷新: 开 (5分)' : '自动刷新: 关';
            btnToggle.style.color = nextVal ? '#38bdf8' : '#94a3b8';
            if (nextVal) {
                scheduleNextRefresh();
            } else if (nextRefreshTimer) {
                clearTimeout(nextRefreshTimer);
            }
        };

        badgeEl.appendChild(statusSpan);
        badgeEl.appendChild(btnToggle);
        document.body.appendChild(badgeEl);
    }

    function updateBadgeStatus(text) {
        createOrUpdateBadge();
        const span = document.getElementById('hud-sync-status');
        if (span) span.innerText = text;
    }

    // -----------------------------------------------------------------
    // 4. 防风控安全定时刷新机制
    // -----------------------------------------------------------------
    function scheduleNextRefresh() {
        if (nextRefreshTimer) clearTimeout(nextRefreshTimer);

        const isAuto = GM_getValue('hud_auto_refresh', true);
        if (!isAuto) return;

        // 5分钟 ± 30秒随机抖动
        const jitter = (Math.random() * 2 - 1) * CONFIG.jitterSeconds;
        const delaySeconds = CONFIG.baseIntervalSeconds + jitter;
        console.log(`[GeminiQuotaHUD] 计划于 ${Math.round(delaySeconds)} 秒后自动刷新配额`);

        nextRefreshTimer = setTimeout(checkAndPerformRefresh, delaySeconds * 1000);
    }

    function checkAndPerformRefresh() {
        const isAuto = GM_getValue('hud_auto_refresh', true);
        if (!isAuto) return;

        if (!navigator.onLine) {
            nextRefreshTimer = setTimeout(checkAndPerformRefresh, 30000);
            return;
        }

        if (!window.location.pathname.includes('/usage')) {
            return;
        }

        // 近 10 秒内用户活跃则顺延 30 秒
        const idleSeconds = (Date.now() - lastUserActivity) / 1000.0;
        if (idleSeconds < 10) {
            console.log(`[GeminiQuotaHUD] 检测到用户最近活跃 (${Math.round(idleSeconds)}s 前)，顺延 30 秒后刷新...`);
            nextRefreshTimer = setTimeout(checkAndPerformRefresh, 30000);
            return;
        }

        console.log('[GeminiQuotaHUD] 执行定时安全刷新...');
        window.location.reload();
    }

    // -----------------------------------------------------------------
    // 5. 页面初次加载与渲染监听
    // -----------------------------------------------------------------
    let lastScanTime = 0;
    function scanAndSync() {
        const now = Date.now();
        if (now - lastScanTime < 2000) return; // 2秒防抖，杜绝频繁触发
        lastScanTime = now;
        const data = extractUsageData();
        if (data) {
            pushToHUD(data);
        }
    }

    let scanCount = 0;
    const initialInterval = setInterval(() => {
        scanCount++;
        createOrUpdateBadge();
        const data = extractUsageData();
        if (data) {
            pushToHUD(data);
            clearInterval(initialInterval);
        } else if (scanCount > 25) {
            clearInterval(initialInterval);
            updateBadgeStatus('⚠️ 页面卡片未就绪');
        }
    }, 600);

    const observer = new MutationObserver(() => {
        scanAndSync();
    });
    observer.observe(document.documentElement, { childList: true, subtree: true });

    scheduleNextRefresh();

})();
"""


def generate_userscript() -> str:
    """生成已填入当前 local_token 和端口的官方用量专属油猴脚本"""
    port = str(config_mgr.local_port)
    token = config_mgr.local_token
    code = TEMPLATE.replace("__LOCAL_PORT__", port).replace("__LOCAL_TOKEN__", token)
    
    USERSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    with open(USERSCRIPT_FILE, "w", encoding="utf-8") as f:
        f.write(code)
    print(f"[Userscript] 已更新并导出油猴脚本: {USERSCRIPT_FILE}")
    return code


if __name__ == "__main__":
    generate_userscript()
