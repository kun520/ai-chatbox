function escapeHtml(value) {
    return String(value == null ? '—' : value).replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
}

function addMessage(html, type = 'ai') {
    const container = document.getElementById('chatHistory');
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

// 判断单元格是否为纯数字（兼容数据库返回的数字或十进制字符串，排除日期/单号等文本）
function isNumericValue(value) {
    if (typeof value === 'number') return Number.isFinite(value);
    if (typeof value === 'string') {
        const trimmed = value.trim();
        return trimmed !== '' && /^-?\d+(\.\d+)?$/.test(trimmed);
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

document.addEventListener('DOMContentLoaded', () => {
    const input = document.getElementById('userInput');
    const send = document.getElementById('sendBtn');
    const clear = document.getElementById('btnClear');
    const hasCompany = Boolean(loginCompanyCode());

    addMessage('直接输入你的问题即可，例如「近三个月每月海运总重量」。');
    if (!hasCompany) {
        addMessage('⚠️ 缺少登录公司编码。请由登录系统使用 <code>?c=公司编码</code> 打开本页面后再提问。');
        input.disabled = true;
        send.disabled = true;
    }

    async function submit() {
        if (!hasCompany) return;
        const question = input.value.trim();
        if (!question) return;
        input.value = '';
        addMessage(escapeHtml(question), 'user');
        const typing = addTyping();
        send.disabled = true;
        try {
            const result = await sendChat(question);
            typing.remove();
            renderAnswer(addMessage(''), result);
        } catch (error) {
            typing.remove();
            addMessage(`❌ ${escapeHtml(error.message)}`);
        } finally {
            send.disabled = !hasCompany;
            input.focus();
        }
    }

    send.addEventListener('click', submit);
    input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); } });
    clear.addEventListener('click', () => { document.getElementById('chatHistory').innerHTML = ''; });
});
