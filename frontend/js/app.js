function escapeHtml(value) {
    return String(value == null ? '—' : value).replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
}

// 欢迎态：空白页面居中显示欢迎语，发出第一条消息后切换为对话流
const WELCOME_HTML = `
    <div class="welcome" id="welcome">
        <p>直接输入你的问题即可，例如「近三个月每月海运总重量」。</p>
        <p>需要录入单证时，输入「创建一个 job」或「create ai booking」：先识别单证，识别成功后自动打开 Job 页面并回填。</p>
    </div>`;

// 四种 Job 页面属于业务系统（ASP.NET）项目，按登录身份里的 domain 拼出完整地址
const JOB_PAGES = {
    'sea-export': { label: '海运出口', code: 'OE', path: 'OceanSystemSoft/OceanExport/OceanBookingDetailYes4.aspx?news=news' },
    'sea-import': { label: '海运进口', code: 'OI', path: 'OceanSystemSoft/OceanImport/OceanBookingDetailImport4.aspx?news=news' },
    'air-export': { label: '空运出口', code: 'AE', path: 'OceanSystemSoft/AirExport/AirHawbDetail4.aspx?news=news' },
    'air-import': { label: '空运进口', code: 'AI', path: 'OceanSystemSoft/AirImport/AirHawbDetailImport4.aspx?news=news' }
};

// 输入「创建一个 job / booking」时选择 Job 页面：支持 oe/oi/ae/ai 缩写，
// 也支持 海运/空运、出口/进口 描述，未指定时默认海运出口
function detectJobPage(text) {
    if (!/(创建|新建|新增|create|new)/i.test(text) || !/(job|booking)/i.test(text)) return '';

    // 直接输入业务缩写：oe 海运出口 / oi 海运进口 / ae 空运出口 / ai 空运进口
    const abbreviation = /\b(oe|oi|ae|ai)\b/i.exec(text);
    if (abbreviation) {
        return { oe: 'sea-export', oi: 'sea-import', ae: 'air-export', ai: 'air-import' }[abbreviation[1].toLowerCase()];
    }

    const firstIndex = pattern => {
        const match = pattern.exec(text);
        return match ? match.index : -1;
    };
    const air = firstIndex(/空运|航空|air/i);
    const sea = firstIndex(/海运|海洋|ocean|sea/i);
    const mode = air !== -1 && (sea === -1 || air < sea) ? 'air' : 'sea';
    const inbound = firstIndex(/进口|import/i);
    const outbound = firstIndex(/出口|export/i);
    const direction = inbound !== -1 && (outbound === -1 || inbound < outbound) ? 'import' : 'export';
    return `${mode}-${direction}`;
}

// 业务系统站点根路径：优先用登录身份里的 domain（如 http://192.168.1.188 或 /gica），缺省退回当前站点
function jobSiteBase() {
    const domain = String((currentIdentity() || {}).domain || '').trim();
    if (!domain) return window.location.origin;
    if (domain.startsWith('/')) return window.location.origin + domain.replace(/\/+$/, '');
    const withScheme = /^https?:\/\//i.test(domain) ? domain : `${window.location.protocol}//${domain}`;
    return withScheme.replace(/\/+$/, '');
}

// Job 页面在业务系统域名下，与本页不同源：只保留窗口引用，用 postMessage 回填
let jobWindow = null;
let jobTargetOrigin = '';
let jobReady = false;           // 业务系统页面已加载完成并发来 CHILD_READY
let jobOpenAttempted = false;   // 已经打开（或尝试打开）过 Job 页面，后续识别不再开新窗口
let pendingJob = null;          // { type, data }：本次识别要回填的 Job 类型与结果

// 先只弹出识别窗口；识别成功后打开 Job 页面，识别窗保持打开以便多次识别
function openOcrModal(jobType) {
    const page = JOB_PAGES[jobType];
    jobWindow = null;
    jobTargetOrigin = '';
    jobReady = false;
    jobOpenAttempted = false;
    pendingJob = { type: jobType, data: null };
    hideOpenJobBar();
    document.getElementById('ocrFrame').src = `ocr.html?t=BL&job=${page.code}&v=${Date.now()}`;
    document.getElementById('ocrModal').hidden = false;
}

function closeOcrModal() {
    document.getElementById('ocrModal').hidden = true;
    document.getElementById('ocrFrame').src = 'about:blank';
    hideOpenJobBar();
}

function hideOpenJobBar() {
    document.getElementById('ocrModalBar').hidden = true;
}

// 浏览器拦截弹窗时，在识别窗顶部提示手动打开（点击才算用户手势，才允许开窗）
function showOpenJobBar(page) {
    document.getElementById('ocrModalBarText').textContent = `识别完成，但浏览器拦截了新窗口，请打开${page.label} Job 页面。`;
    document.getElementById('ocrOpenJobBtn').textContent = `打开${page.label} Job 页面并回填`;
    document.getElementById('ocrModalBar').hidden = false;
}

// Job 页面加载完会 postMessage CHILD_READY，收到后再发识别结果；
// 页面未就绪时结果先留在 pendingJob 里，就绪后自动补发。
function sendJobResult() {
    if (!pendingJob || !jobReady || !jobWindow || jobWindow.closed) return;
    jobWindow.postMessage({ type: 'OCR_RESULT', data: pendingJob.data || {} }, jobTargetOrigin);
}

// 打开 Job 页面（每次「创建一个 job」只开一次，之后复用同一个页面）
function openJobPage() {
    if (!pendingJob) return false;
    const page = JOB_PAGES[pendingJob.type];
    const url = `${jobSiteBase()}/${page.path}`;
    jobTargetOrigin = new URL(url).origin;
    jobReady = false;
    const opened = window.open(url, '_blank');
    jobOpenAttempted = true;
    if (!opened) {
        showOpenJobBar(page);
        return false;
    }
    jobWindow = opened;
    hideOpenJobBar();
    return true;
}

function handleOcrResult(data) {
    if (!pendingJob) return;
    pendingJob.data = data || {};
    const page = JOB_PAGES[pendingJob.type];
    hideOpenJobBar();

    // 已经打开过 Job 页面：直接用最新结果更新，不再开新窗口
    if (jobWindow && !jobWindow.closed) {
        if (jobReady) {
            sendJobResult();
            addMessage(`已把本次识别结果更新到${escapeHtml(page.label)} Job 页面。`);
        } else {
            addMessage(`${escapeHtml(page.label)} Job 页面还在加载，就绪后会自动回填本次识别结果。`);
        }
        return;
    }
    if (jobOpenAttempted) {
        showOpenJobBar(page);
        return;
    }
    if (openJobPage()) {
        addMessage(`识别完成，正在打开${escapeHtml(page.label)} Job 页面并回填识别结果。可以继续识别，结果会更新到同一页面。`);
    }
}

// 消息统一解析：业务系统的子页面用 JSON 字符串发送，本站 OCR 页面发送对象
function parseMessage(data) {
    if (typeof data === 'string') {
        try {
            return JSON.parse(data);
        } catch (ignored) {
            return null;
        }
    }
    return data && typeof data === 'object' ? data : null;
}

window.addEventListener('message', event => {
    const payload = parseMessage(event.data);
    if (!payload) return;

    // 业务系统 Job 页面加载完成：即使 window.open 没返回引用，也可以用 event.source 回填
    if (payload.type === 'CHILD_READY') {
        if (!jobOpenAttempted || event.origin !== jobTargetOrigin || !event.source) return;
        jobWindow = event.source;
        jobReady = true;
        hideOpenJobBar();
        sendJobResult();
        return;
    }

    // 本站 OCR 页面的回传
    if (event.origin !== window.location.origin) return;
    if (payload.type === 'OCR_RESULT') {
        handleOcrResult(payload.data);
    } else if (payload.type === 'OCR_CLOSE') {
        closeOcrModal();
    }
});

document.getElementById('ocrOpenJobBtn').addEventListener('click', () => {
    if (!pendingJob) return;
    const page = JOB_PAGES[pendingJob.type];
    if (openJobPage()) {
        addMessage(`正在打开${escapeHtml(page.label)} Job 页面，页面就绪后自动回填识别结果。`);
    }
});
document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !document.getElementById('ocrModal').hidden) closeOcrModal();
});

function resetChat() {
    document.getElementById('chatHistory').innerHTML = WELCOME_HTML;
    document.getElementById('chatPanel').classList.add('empty');
    document.querySelectorAll('.asking-item.active').forEach(node => node.classList.remove('active'));
}

function addMessage(html, type = 'ai') {
    const container = document.getElementById('chatHistory');
    const panel = document.getElementById('chatPanel');
    if (panel.classList.contains('empty')) {
        panel.classList.remove('empty');
        container.innerHTML = '';
    }
    const item = document.createElement('div');
    item.className = `chat-message ${type}`;
    item.innerHTML = html;
    const time = document.createElement('span');
    time.className = 'time';
    time.textContent = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
    item.appendChild(time);
    container.appendChild(item);
    container.scrollTop = container.scrollHeight;
    return item;
}

function addTyping() { return addMessage('<div class="typing-indicator"><span></span><span></span><span></span></div>', 'ai'); }

// 表头：下划线改为空格，每个单词首字母大写，例如 year_month -> Year Month
function formatHeader(key) {
    return String(key)
        .split('_')
        .filter(Boolean)
        .map(segment => segment.charAt(0).toUpperCase() + segment.slice(1))
        .join(' ');
}

// 判断单元格是否为纯数字（兼容数字、普通数字字符串及 0E-7 这类科学计数法字符串，排除日期/单号等文本）
function isNumericValue(value) {
    if (typeof value === 'number') return Number.isFinite(value);
    if (typeof value === 'string') {
        const trimmed = value.trim();
        return trimmed !== '' && /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(trimmed);
    }
    return false;
}

// 列名（忽略大小写）含 cbm 即视为体积列，保留 4 位小数
function isCbmColumn(key) {
    return typeof key === 'string' && key.toLowerCase().includes('cbm');
}

// 年月日相关列（year/month/day/date 或 年/月/日）原样显示，不加千分位和小数
function isDateColumn(key) {
    if (typeof key !== 'string') return false;
    return /(^|[_\W])(year|month|day|date)([_\W]|$)/i.test(key) || /[年月日]/.test(key);
}

// 数字格式化：固定小数位 + 千分位分隔符
function formatNumber(value, decimals) {
    const num = typeof value === 'number' ? value : parseFloat(String(value).trim());
    return num.toLocaleString('en-US', {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
    });
}

function formatCell(key, value) {
    if (value == null) return escapeHtml('—');
    if (!isDateColumn(key) && isNumericValue(value)) {
        return formatNumber(value, isCbmColumn(key) ? 4 : 2);
    }
    return escapeHtml(value);
}

function buildTable(table) {
    const columns = table.columns && table.columns.length ? table.columns : Object.keys(table.rows[0]);
    const head = columns.map(key => `<th>${escapeHtml(formatHeader(key))}</th>`).join('');
    const body = table.rows.map(row => `<tr>${columns.map(key => `<td>${formatCell(key, row[key])}</td>`).join('')}</tr>`).join('');
    const wrapper = document.createElement('div');
    wrapper.innerHTML = `<div class="table-wrapper"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`
        + (table.truncated ? '<p class="table-note">结果较多，仅显示部分记录。</p>' : '');
    return wrapper;
}

function renderAnswer(parent, result) {
    const time = parent.querySelector('.time');

    const body = document.createElement('div');
    body.className = 'answer-text';
    body.textContent = result.answer || '未生成回答。';
    parent.insertBefore(body, time);

    if (result.table && result.table.rows && result.table.rows.length) {
        parent.insertBefore(buildTable(result.table), time);
    }

    const sources = Array.from(new Map((result.sources || []).map(item => [`${item.source}/${item.page == null ? '-' : item.page}`, item])).values());
    if (sources.length) {
        const list = document.createElement('div');
        list.className = 'sources';
        list.textContent = '来源：' + sources.map(item => `${item.source}/${item.page == null ? '-' : item.page}`).join('，');
        parent.insertBefore(list, time);
    }
}

// 历史提问时间显示为 MM-DD HH:mm
function formatAskingTime(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const pad = number => String(number).padStart(2, '0');
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function renderAskingList(items) {
    const list = document.getElementById('askingsList');
    list.innerHTML = '';
    if (!items.length) {
        list.innerHTML = '<p class="asking-empty">暂无提问记录</p>';
        return;
    }
    items.forEach(item => {
        const timeText = formatAskingTime(item.create_date);
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'asking-item';
        button.dataset.id = String(item.id);
        button.title = item.question; // 问题过长被省略时，悬停显示全文
        button.innerHTML = `<span class="asking-question">${escapeHtml(item.question)}</span>`
            + (timeText ? `<span class="asking-time">${escapeHtml(timeText)}</span>` : '');
        button.addEventListener('click', () => openAsking(item, button));
        list.appendChild(button);
    });
}

async function loadAskings() {
    try {
        const data = await fetchAskings();
        renderAskingList(data.items || []);
    } catch (error) {
        document.getElementById('askingsList').innerHTML = `<p class="asking-empty">${escapeHtml(error.message)}</p>`;
    }
}

// 点击左侧历史提问：把问题复制到输入框，客户可在此基础上修改后再提问
function openAsking(item, button) {
    document.querySelectorAll('.asking-item.active').forEach(node => node.classList.remove('active'));
    button.classList.add('active');
    const input = document.getElementById('userInput');
    input.value = item.question;
    input.focus();
    input.selectionStart = input.selectionEnd = input.value.length;
}

document.addEventListener('DOMContentLoaded', async () => {
    const input = document.getElementById('userInput');
    const send = document.getElementById('sendBtn');

    // 用 货代 页面的一次性令牌换取会话；无论成功与否都把令牌从地址栏移除
    const token = new URLSearchParams(window.location.search).get('t');
    let loginError = '';
    if (token) {
        try {
            const data = await exchangeSso(token);
            writeIdentity({ session: data.session, company: data.company_code, user: data.user, domain: data.domain || '' });
        } catch (error) {
            loginError = error.message;
        }
        stripUrlParam('t');
    }

    const identity = currentIdentity();
    const hasLogin = Boolean(identity && identity.company && identity.user);
    document.getElementById('loginInfo').textContent = hasLogin ? `${identity.company} / ${identity.user}` : '— / —';

    resetChat();
    if (!hasLogin) {
        addMessage(`⚠️ ${escapeHtml(loginError || '缺少登录信息，请从业务系统打开本页面后再提问。')}`);
        input.disabled = true;
        send.disabled = true;
    } else {
        loadAskings();
    }

    // 输入框随内容自适应高度
    function autoSize() {
        input.style.height = 'auto';
        input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
    }

    async function submit() {
        if (!hasLogin) return;
        const question = input.value.trim();
        if (!question) return;
        // 创建 Job 的指令不进入对话：先弹识别窗口，识别成功后再打开 Job 页面并回填
        const jobPage = detectJobPage(question);
        if (jobPage) {
            input.value = '';
            autoSize();
            openOcrModal(jobPage);
            return;
        }
        input.value = '';
        autoSize();
        addMessage(escapeHtml(question), 'user');
        const typing = addTyping();
        send.disabled = true;
        try {
            const result = await sendChat(question);
            typing.remove();
            renderAnswer(addMessage(''), result);
            loadAskings();
        } catch (error) {
            typing.remove();
            addMessage(`❌ ${escapeHtml(error.message)}`);
        } finally {
            send.disabled = !hasLogin;
            input.focus();
        }
    }

    send.addEventListener('click', submit);
    input.addEventListener('input', autoSize);
    input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); } });
});
