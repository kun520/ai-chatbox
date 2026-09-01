function escapeHtml(value) {
    return String(value ?? '—').replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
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

function renderTable(parent, rows) {
    if (!rows.length) { parent.insertAdjacentHTML('beforeend', '<p class="empty-result">查询成功，但没有匹配记录。</p>'); return; }
    const headers = Object.keys(rows[0]);
    const head = headers.map(key => `<th>${escapeHtml(key)}</th>`).join('');
    const body = rows.map(row => `<tr>${headers.map(key => `<td>${escapeHtml(row[key])}</td>`).join('')}</tr>`).join('');
    parent.insertAdjacentHTML('beforeend', `<div class="table-wrapper"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`);
}

document.addEventListener('DOMContentLoaded', () => {
    const input = document.getElementById('userInput');
    const send = document.getElementById('sendBtn');
    const clear = document.getElementById('btnClear');
    addMessage('输入你的数据问题。我会结合数据库结构生成 <strong>只读 T-SQL</strong>，执行后把结果显示成表格。<br><span style="font-size:12px;color:#64748b">例如：近三个月每月海运总重量；列出本月前 20 条海运作业。</span>');

    async function submit() {
        const question = input.value.trim();
        if (!question) return;
        input.value = '';
        addMessage(escapeHtml(question), 'user');
        const typing = addTyping();
        send.disabled = true;
        try {
            const result = await sendQuery(question);
            typing.remove();
            const message = addMessage('');
            renderTable(message, result.data);
        } catch (error) {
            typing.remove();
            addMessage(`❌ ${escapeHtml(error.message)}`);
        } finally {
            send.disabled = false;
            input.focus();
        }
    }
    send.addEventListener('click', submit);
    input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); } });
    clear.addEventListener('click', () => { document.getElementById('chatHistory').innerHTML = ''; });
});
