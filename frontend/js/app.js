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

function buildTable(table) {
    const columns = table.columns && table.columns.length ? table.columns : Object.keys(table.rows[0]);
    const head = columns.map(key => `<th>${escapeHtml(key)}</th>`).join('');
    const body = table.rows.map(row => `<tr>${columns.map(key => `<td>${escapeHtml(row[key])}</td>`).join('')}</tr>`).join('');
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
