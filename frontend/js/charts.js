// 图表渲染（使用 ECharts）
function renderTable(data) {
    if (!data || data.length === 0) return '<div class="empty-state"><div class="icon">📭</div><div>无数据</div></div>';
    
    const displayData = data.slice(0, 20);
    const headers = Object.keys(displayData[0]);
    let html = `<table><thead><tr>`;
    headers.forEach(h => html += `<th>${h}</th>`);
    html += `</tr></thead><tbody>`;
    
    displayData.forEach(row => {
        html += `<tr>`;
        headers.forEach(h => {
            let val = row[h];
            if (typeof val === 'boolean') val = val ? '✅' : '❌';
            if (h === 'amount' || h === 'total_spent' || h === 'tax') val = formatCurrency(val);
            if (h === 'date' || h === 'due_date') val = val || '—';
            html += `<td>${val ?? '—'}</td>`;
        });
        html += `</tr>`;
    });
    html += `</tbody></table>`;
    if (data.length > 20) {
        html += `<div style="margin-top:10px;font-size:12px;color:#94a3b8;">显示前20条，共 ${data.length} 条</div>`;
    }
    return html;
}

function renderPie(container, data) {
    if (!data || data.length === 0) return;
    // 按类型分组
    const groups = {};
    data.forEach(d => {
        const key = d.type || d.status || '其他';
        groups[key] = (groups[key] || 0) + 1;
    });
    const pieData = Object.entries(groups).map(([name, value]) => ({ name, value }));
    
    const chart = echarts.init(container);
    chart.setOption({
        tooltip: { trigger: 'item', formatter: '{a} <br/>{b}: {c} ({d}%)' },
        legend: { orient: 'vertical', left: 'left', top: 'center' },
        series: [{
            name: '分布',
            type: 'pie',
            radius: ['40%', '70%'],
            avoidLabelOverlap: true,
            itemStyle: { borderRadius: 8, borderColor: '#fff', borderWidth: 2 },
            label: { show: true, formatter: '{b}\n{d}%' },
            data: pieData,
        }]
    });
    return chart;
}

function renderBar(container, data) {
    if (!data || data.length === 0) return;
    // 按客户或类型聚合
    const groups = {};
    data.forEach(d => {
        const key = d.customer || d.type || '其他';
        if (!groups[key]) groups[key] = { count: 0, amount: 0 };
        groups[key].count += 1;
        groups[key].amount += (d.amount || 0);
    });
    const sorted = Object.entries(groups)
        .sort((a, b) => b[1].amount - a[1].amount)
        .slice(0, 8);
    
    const names = sorted.map(s => s[0]);
    const counts = sorted.map(s => s[1].count);
    const amounts = sorted.map(s => Math.round(s[1].amount));
    
    const chart = echarts.init(container);
    chart.setOption({
        tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            formatter: function(params) {
                const idx = params[0].dataIndex;
                return `<strong>${names[idx]}</strong><br/>订单数: ${counts[idx]}<br/>金额: ${formatCurrency(amounts[idx])}`;
            }
        },
        legend: { data: ['订单数', '总金额'] },
        grid: { left: '8%', right: '6%', bottom: '10%', top: '12%', containLabel: true },
        xAxis: { type: 'category', data: names, axisLabel: { rotate: 25, fontSize: 11 } },
        yAxis: [
            { type: 'value', name: '订单数', nameTextStyle: { fontSize: 11 }, splitLine: { lineStyle: { color: '#f1f5f9', type: 'dashed' } } },
            { type: 'value', name: '金额 (¥)', nameTextStyle: { fontSize: 11 }, splitLine: { show: false } }
        ],
        series: [
            { name: '订单数', type: 'bar', data: counts, itemStyle: { borderRadius: [4,4,0,0], color: '#3b82f6' }, barWidth: '30%' },
            { name: '总金额', type: 'bar', yAxisIndex: 1, data: amounts, itemStyle: { borderRadius: [4,4,0,0], color: '#f59e0b' }, barWidth: '30%' }
        ]
    });
    return chart;
}

function formatCurrency(val) {
    if (val === undefined || val === null) return '—';
    const num = parseFloat(val);
    if (isNaN(num)) return '—';
    return '¥' + num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}