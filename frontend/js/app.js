function escapeHtml(value) {
    return String(value == null ? '—' : value).replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
}

// 欢迎态：空白页面居中显示欢迎语，发出第一条消息后切换为对话流
const WELCOME_HTML = `
    <div class="welcome" id="welcome">
        <p>直接输入你的问题即可，例如「近三个月每月海运总重量」。</p>
    </div>`;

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
