/**
 * Insights Tab - ticket economics from live vietlott.vn prizes and the
 * walk-forward evaluation of every prediction strategy on real draws.
 * Depends on globals: DATA_BASE, currentGame, fetchJSON (app.js), esc, formatVND (ai-autoplay-tab.js)
 */

const STRATEGY_LABELS = {
    random: 'Chọn ngẫu nhiên', hot: 'Số nóng (100 kỳ)', cold: 'Số lạnh (100 kỳ)',
    overdue: 'Số lâu chưa ra', statistical: 'Thống kê (hiện dùng)',
    random_forest: 'Random Forest + GB', lstm: 'LSTM',
};
const SIGNIFICANCE = 0.05;

let economicsData = null;

async function loadInsights() {
    if (!economicsData) economicsData = await fetchJSON(`${DATA_BASE}/economics.json`);
    renderEconomics(economicsData);
    renderEvaluation(await fetchJSON(`${DATA_BASE}/${currentGame}_evaluation.json`));
}

function formatBigVND(amount) {
    if (amount == null) return '--';
    return Math.abs(amount) >= 1e9 ? (amount / 1e9).toFixed(1) + ' tỷ' : Math.round(amount).toLocaleString('vi-VN') + 'đ';
}

function renderEconomics(data) {
    const el = document.getElementById('insEconomics');
    const games = data?.games ? Object.values(data.games) : [];
    if (!games.length) {
        el.innerHTML = '<p style="color:var(--text-muted)">Chưa có dữ liệu giải thưởng.</p>';
        return;
    }
    let html = `<div class="history-table"><table><thead><tr>
        <th>Loại hình</th><th>Jackpot hiện tại</th><th>Vé bán/kỳ (ước tính)</th>
        <th>Kỳ vọng mỗi vé 10.000đ</th><th>Tiền về TB</th><th>Trúng giải bất kỳ</th><th>Jackpot hòa vốn</th>
    </tr></thead><tbody>`;
    games.forEach(g => {
        const v = g.value;
        html += `<tr>
            <td><strong>${esc(g.name)}</strong><br><span style="color:var(--text-muted);font-size:0.8rem">${g.live ? 'Kỳ #' + esc(g.draw_id) : 'Jackpot tối thiểu (không lấy được dữ liệu sống)'}</span></td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(formatBigVND(g.jackpot))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${g.tickets_sold ? esc(Math.round(g.tickets_sold).toLocaleString('vi-VN')) : '--'}</td>
            <td style="font-family:'JetBrains Mono',monospace;color:#ef4444;font-weight:600">${esc(formatBigVND(v.expected_value))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc((v.return_ratio * 100).toFixed(1))}%</td>
            <td style="font-family:'JetBrains Mono',monospace">1/${esc(Math.round(1 / v.p_any_prize))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(formatBigVND(g.break_even_jackpot))}</td>
        </tr>`;
    });
    el.innerHTML = html + '</tbody></table></div>';

    const worst = games.reduce((a, b) => (a.value.expected_value < b.value.expected_value ? a : b));
    const loss = Math.round(-worst.value.expected_value).toLocaleString('vi-VN');
    const tips = [
        `Mỗi vé 10.000đ trung bình chỉ thu về khoảng ${Math.round(worst.value.return_ratio * 100)}–${Math.round(Math.max(...games.map(g => g.value.return_ratio)) * 100)}% (mất ~${loss}đ/vé, đã tính thuế TNCN 10% và khả năng chia jackpot). Hãy coi tiền mua vé là chi phí giải trí, chỉ chi số tiền bạn chấp nhận mất hết.`,
        'Mua nhiều vé hoặc vé bao không làm tăng tỷ lệ hoàn vốn trên mỗi đồng — chỉ làm khoản lỗ kỳ vọng tăng theo đúng số tiền bỏ ra.',
        `Giá trị kỳ vọng chỉ dương khi jackpot vượt ngưỡng hòa vốn (${games.map(g => esc(g.name) + ' ≈ ' + esc(formatBigVND(g.break_even_jackpot))).join(', ')} ở lượng vé hiện tại); khi jackpot lớn lượng vé bán tăng nên ngưỡng thực tế còn cao hơn. Kể cả khi đó, gần như mọi người mua vẫn lỗ.`,
        'Trên dữ liệu thật, chưa chiến lược chọn số nào vượt may rủi một cách đáng tin (xem kiểm định bên dưới). Kể cả khi một chiến lược nhỉnh hơn vài phần trăm số trùng, mức đó không thể bù khoản lỗ ~2/3 giá vé. Điều duy nhất bạn thực sự kiểm soát được là ngân sách.',
    ];
    document.getElementById('insTips').innerHTML = tips.map(t => `<li>${t}</li>`).join('');
}

function renderEvaluation(report) {
    const el = document.getElementById('insEvaluation');
    const summary = document.getElementById('insEvalSummary');
    if (!report?.strategies) {
        el.innerHTML = '<p style="color:var(--text-muted)">Chưa có kiểm định cho loại hình này (chỉ áp dụng cho Power 6/55, Mega 6/45, Power 5/35, Keno).</p>';
        summary.textContent = '';
        return;
    }
    let html = `<div class="history-table"><table><thead><tr>
        <th>Chiến lược</th><th>TB số trùng</th><th>May rủi (lý thuyết)</th><th>Chênh lệch</th><th>z</th><th>p-value</th><th>Kết luận</th>
    </tr></thead><tbody>`;
    report.strategies.forEach(s => {
        const significant = s.p_value < SIGNIFICANCE;
        html += `<tr>
            <td>${esc(STRATEGY_LABELS[s.name] || s.name)}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(s.mean_matches.toFixed(3))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(s.expected_matches.toFixed(3))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc((s.lift_pct >= 0 ? '+' : '') + s.lift_pct.toFixed(1))}%</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(s.z.toFixed(2))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(s.p_value.toFixed(3))}</td>
            <td>${significant ? '<span style="color:#f59e0b">Khác may rủi (cần kiểm chứng)</span>' : 'Không khác may rủi'}</td>
        </tr>`;
    });
    el.innerHTML = html + '</tbody></table></div>';

    const sel = report.selection;
    const u = report.randomness.uniformity;
    const rep = report.randomness.repeat_from_previous_draw;
    summary.innerHTML = [
        `Kiểm tra walk-forward trên <strong>${esc(report.test_draws)}</strong> kỳ gần nhất (tổng ${esc(report.total_draws.toLocaleString('vi-VN'))} kỳ thật): mỗi kỳ, mô hình chỉ được thấy các kỳ trước đó; huấn luyện lại sau mỗi ${esc(report.retrain_every)} kỳ; mỗi vé ${esc(report.ticket_size)} số.`,
        `"Chọn mô hình tốt nhất": ở nửa đầu, <strong>${esc(STRATEGY_LABELS[sel.chosen] || sel.chosen)}</strong> dẫn đầu (TB ${esc(sel.selection_mean.toFixed(3))}); sang nửa sau chưa từng thấy nó đạt ${esc(sel.holdout_mean.toFixed(3))} so với may rủi ${esc(report.expected_matches.toFixed(3))} (p=${esc(sel.holdout_p_value.toFixed(3))}).`,
        `Dữ liệu có ngẫu nhiên không? ${u.p_value < SIGNIFICANCE ? 'Có dấu hiệu tần suất các số không đều' : 'Không có bằng chứng tần suất các số bị lệch'}: chi-square p=${esc(u.p_value.toFixed(3))} (số ra nhiều nhất ${esc(u.hottest.number)}: ${esc(u.hottest.count)} lần, ít nhất ${esc(u.coldest.number)}: ${esc(u.coldest.count)} lần, kỳ vọng ${esc(u.expected_count)}). Số của kỳ trước lặp lại ở kỳ sau: p=${esc(rep.p_value.toFixed(3))}.`,
        `p-value &lt; ${SIGNIFICANCE} mới được coi là khác may rủi. Trang này chạy khoảng 25 kiểm định (7 chiến lược × 4 loại hình), nên trung bình sẽ có ~1 kết quả "đạt" thuần do ngẫu nhiên. Một tín hiệu chỉ đáng tin khi vượt cả nửa sau (holdout) và tiếp tục lặp lại khi có thêm kỳ quay mới.`,
    ].map(t => `<p style="margin-bottom:8px">${t}</p>`).join('');
}
