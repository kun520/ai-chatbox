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
    return params.get('company_code') || params.get('c') || '';
}

async function sendQuery(text) {
    const companyCode = loginCompanyCode();
    if (!companyCode) {
        throw new Error('缺少登录公司编码。请由登录系统使用 ?company_code=公司编码 打开本页面。');
    }
    const resp = await fetch(`${API_BASE}/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, thread_id: 'web', company_code: companyCode })
    });
    if (!resp.ok) {
        const err = await resp.json();
        throw new Error(err.detail?.error || '请求失败');
    }
    return resp.json();
}

