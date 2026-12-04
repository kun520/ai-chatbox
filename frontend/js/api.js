// 动态获取当前页面的基础路径（如 '/chatbox' 或 ''）
function getBasePath() {
    // 去掉尾部斜杠，保留路径部分（例如 '/chatbox' 或 ''）
    const path = window.location.pathname.replace(/\/$/, '');
    // 如果路径以 '/index.html' 结尾，去掉它（因为可能直接访问文件）
    return path.replace(/\/index\.html$/, '');
}

// 构造 API 基础 URL（如 '/chatbox/api' 或 '/api'）
function getApiBase() {
    const base = getBasePath();
    return base ? base + '/api' : '/api';
}

const API_BASE = getApiBase();

function loginCompanyCode() {
    const params = new URLSearchParams(window.location.search);
    return params.get('c') || '';
}

// 每个浏览器标签页一个会话 id，避免多人共享服务端会话记忆
function sessionThreadId() {
    const key = 'chatbox_thread_id';
    let id = sessionStorage.getItem(key);
    if (!id) {
        id = window.crypto && crypto.randomUUID
            ? crypto.randomUUID()
            : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
        sessionStorage.setItem(key, id);
    }
    return id;
}

async function requestJson(path, body) {
    const companyCode = loginCompanyCode();
    if (!companyCode) {
        throw new Error('缺少登录公司编码。请由登录系统使用 ?c=公司编码 打开本页面。');
    }
    const resp = await fetch(`${API_BASE}/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, company_code: companyCode })
    });
    if (!resp.ok) {
        let payload = null;
        try { payload = await resp.json(); } catch (ignored) { /* 非 JSON 错误体 */ }
        const detail = payload && payload.detail;
        const message = (detail && detail.error) || (typeof detail === 'string' ? detail : '') || (payload && payload.error) || '请求失败';
        throw new Error(message);
    }
    return resp.json();
}

async function sendChat(text) {
    return requestJson('chat', { message: text, thread_id: sessionThreadId() });
}
