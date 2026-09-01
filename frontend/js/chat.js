// 聊天交互相关函数
function addMessage(text, type = 'ai') {
    const container = document.getElementById('chatHistory');
    const div = document.createElement('div');
    div.className = `chat-message ${type}`;
    div.innerHTML = text;
    const time = document.createElement('span');
    time.className = 'time';
    time.textContent = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
    div.appendChild(time);
    container.appendChild(div);
    container.scrollTop = container.scrollHeight;
    return div;  // 返回元素以便后续操作
}

function addTyping() {
    const container = document.getElementById('chatHistory');
    const div = document.createElement('div');
    div.className = 'chat-message ai';
    div.id = 'typingIndicator';
    div.innerHTML = `
        <div class="typing-indicator">
            <span></span><span></span><span></span>
        </div>
        <span class="time">思考中…</span>
    `;
    container.appendChild(div);
    container.scrollTop = container.scrollHeight;
    return div;
}

function removeTyping() {
    const el = document.getElementById('typingIndicator');
    if (el) el.remove();
}

// 生成汇总信息（用于消息头部）
function buildSummary(meta) {
    const typeMap = { ocean: '海运', air: '空运', invoice: '发票', customer: '客户' };
    const type = typeMap[meta.type] || meta.type;
    let aggLabel = '';
    if (meta.agg_field === 'total_weight') aggLabel = '总重量 (kg)';
    else if (meta.agg_field === 'total_package') aggLabel = '总件数';
    else if (meta.agg_field === 'total_cbm') aggLabel = '总体积 (CBM)';
    else aggLabel = '总计';
    return `📊 <strong>${type}</strong> · 时间范围：${meta.time_range}<br />共 <strong>${meta.total}</strong> 条记录，${aggLabel}：<strong>${meta.total_value?.toFixed(2) || '0'}</strong>`;
}