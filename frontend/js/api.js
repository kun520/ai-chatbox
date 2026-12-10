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

const IDENTITY_KEY = 'mce_identity';

// 登录身份：一次性令牌换取后缓存在标签页会话中
function readIdentity() {
    try {
        const raw = sessionStorage.getItem(IDENTITY_KEY);
        return raw ? JSON.parse(raw) : null;
    } catch (ignored) {
        return null;
    }
}

function writeIdentity(identity) {
    sessionStorage.setItem(IDENTITY_KEY, JSON.stringify(identity));
}

function clearIdentity() {
    sessionStorage.removeItem(IDENTITY_KEY);
}

// 当前登录身份：由一次性令牌换取后缓存在 sessionStorage
function currentIdentity() {
    return readIdentity();
}

// 用 货代 生成的一次性令牌换取会话
async function exchangeSso(token) {
    const resp = await fetch(`${API_BASE}/sso`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token })
    });
    if (!resp.ok) throw await errorFromResponse(resp);
    return resp.json();
}

// 拿到登录信息后把 t 从地址栏抹掉
function stripUrlParam(name) {
    const url = new URL(window.location.href);
    if (!url.searchParams.has(name)) return;
    url.searchParams.delete(name);
    const search = url.searchParams.toString();
    history.replaceState({}, '', url.pathname + (search ? `?${search}` : '') + url.hash);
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

async function errorFromResponse(resp) {
    let payload = null;
    try { payload = await resp.json(); } catch (ignored) { /* 非 JSON 错误体 */ }
    const detail = payload && payload.detail;
    const message = (detail && detail.error) || (typeof detail === 'string' ? detail : '') || (payload && payload.error) || '请求失败';
    return new Error(message);
}

// 登录信息必须齐全：会话已换取
function requireIdentity() {
    const identity = currentIdentity();
    if (!identity) {
        throw new Error('缺少登录信息，请从业务系统打开本页面。');
    }
    return identity;
}

async function requestJson(path, body) {
    const identity = requireIdentity();
    const resp = await fetch(`${API_BASE}/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Session': identity.session },
        body: JSON.stringify(body)
    });
    if (!resp.ok) {
        if (resp.status === 401) clearIdentity();
        throw await errorFromResponse(resp);
    }
    return resp.json();
}

async function requestGet(path) {
    const identity = requireIdentity();
    const resp = await fetch(`${API_BASE}/${path}`, { headers: { 'X-Session': identity.session } });
    if (!resp.ok) {
        if (resp.status === 401) clearIdentity();
        throw await errorFromResponse(resp);
    }
    return resp.json();
}

async function sendChat(text) {
    return requestJson('chat', { message: text, thread_id: sessionThreadId() });
}

// 左侧历史提问
async function fetchAskings() {
    return requestGet('askings');
}
