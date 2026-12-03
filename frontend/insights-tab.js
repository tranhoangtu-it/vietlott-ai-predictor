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
const EVALUATED_GAMES = ['power655', 'mega645', 'power535', 'keno']; // GAME_SPECS in model_evaluation.py
const BACKTEST_SPECS = {
    power655: { name: 'Power 6/55', pool: 55, drawn: 6, pick: 6 },
    mega645:  { name: 'Mega 6/45',  pool: 45, drawn: 6, pick: 6 },
    keno:     { name: 'Keno bậc 10', pool: 80, drawn: 20, pick: 10 },
};

let economicsData = null;

async function loadInsights() {
    initTicketBacktester();
    if (!economicsData) economicsData = await fetchJSON(`${DATA_BASE}/economics.json`);
    renderEconomics(economicsData);
    renderEvaluation(EVALUATED_GAMES.includes(currentGame)
        ? await fetchJSON(`${DATA_BASE}/${currentGame}_evaluation.json`) : null);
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
    const fixedRows = renderFixedOdds(data.fixed_odds);
    renderBankrollRisk(games);

    const worst = games.reduce((a, b) => (a.value.expected_value < b.value.expected_value ? a : b));
    const loss = Math.round(-worst.value.expected_value).toLocaleString('vi-VN');
    const tips = [
        `Mỗi vé 10.000đ trung bình chỉ thu về khoảng ${Math.round(worst.value.return_ratio * 100)}–${Math.round(Math.max(...games.map(g => g.value.return_ratio)) * 100)}% (mất ~${loss}đ/vé, đã tính thuế TNCN 10% và khả năng chia jackpot). Hãy coi tiền mua vé là chi phí giải trí, chỉ chi số tiền bạn chấp nhận mất hết.`,
        'Mua nhiều vé hoặc vé bao không làm tăng tỷ lệ hoàn vốn trên mỗi đồng — chỉ làm khoản lỗ kỳ vọng tăng theo đúng số tiền bỏ ra.',
        ...(fixedRows.length ? [`Nếu vẫn muốn chơi, các trò giải cố định hoàn trả cao hơn trên mỗi đồng (${fixedRows.map(r => esc(r.label) + ' ' + Math.round(r.ratio * 100) + '%').join(', ')}) so với ${Math.round(Math.max(...games.map(g => g.value.return_ratio)) * 100)}% của xổ số jackpot. Nhưng Bingo18 và Keno quay mỗi 10 phút nên tiền mất rất nhanh nếu chơi liên tục — hãy giới hạn số lượt, không chỉ số tiền mỗi lượt.`] : []),
        `Giá trị kỳ vọng chỉ dương khi jackpot vượt ngưỡng hòa vốn (${games.map(g => esc(g.name) + ' ≈ ' + esc(formatBigVND(g.break_even_jackpot))).join(', ')} ở lượng vé hiện tại); khi jackpot lớn lượng vé bán tăng nên ngưỡng thực tế còn cao hơn. Kể cả khi đó, gần như mọi người mua vẫn lỗ.`,
        `Trên dữ liệu thật, chưa chiến lược chọn số nào vượt may rủi một cách đáng tin (xem kiểm định bên dưới). Kể cả khi một chiến lược nhỉnh hơn vài phần trăm số trùng, mức đó không thể bù khoản mất ${Math.round((1 - Math.max(...fixedRows.map(r => r.ratio), ...games.map(g => g.value.return_ratio))) * 100)}–${Math.round((1 - worst.value.return_ratio) * 100)}% giá vé. Điều duy nhất bạn thực sự kiểm soát được là ngân sách.`,
    ];
    document.getElementById('insTips').innerHTML = tips.map(t => `<li>${t}</li>`).join('');
}

// Fixed-prize games: exact theoretical return vs what the real draw history actually paid
function renderFixedOdds(fixed) {
    const el = document.getElementById('insFixedOdds');
    const rows = [];
    const bingo = fixed?.bingo18;
    if (bingo?.bets?.length) {
        const byRatio = [...bingo.bets].sort((a, b) => b.return_ratio - a.return_ratio);
        const pick = key => bingo.bets.find(b => b.bet === key);
        [byRatio[0], pick('big'), byRatio[byRatio.length - 1]].filter(Boolean).forEach(b => rows.push({
            game: 'Bingo18', label: `Bingo18 – ${b.label}`, ratio: b.return_ratio, realized: b.realized_return,
            note: `${bingo.draws.toLocaleString('vi-VN')} kỳ`,
        }));
    }
    if (fixed?.max3d) rows.push({ game: 'Max 3D', label: 'Max 3D – 1 bộ ba đúng thứ tự', ratio: fixed.max3d.return_ratio,
        realized: fixed.max3d.realized?.realized_return, note: `${(fixed.max3d.realized?.draws || 0).toLocaleString('vi-VN')} kỳ` });
    if (fixed?.keno) rows.push({ game: 'Keno', label: 'Keno bậc 10', ratio: fixed.keno.return_ratio, realized: null,
        note: 'chưa tính trần trả thưởng 10 tỷ/kỳ' });

    if (!rows.length) { el.innerHTML = ''; return []; }
    const pct = v => v == null ? '--' : (v * 100).toFixed(1) + '%';
    let html = `<h3 style="margin:20px 0 8px;font-size:1rem">Trò giải cố định (tính chính xác theo bảng giải chính thức)</h3>
        <div class="history-table"><table><thead><tr>
        <th>Kiểu cược</th><th>Tiền về (lý thuyết)</th><th>Thực tế trên dữ liệu thật</th><th>Mất TB mỗi 10.000đ</th>
    </tr></thead><tbody>`;
    rows.forEach(r => {
        html += `<tr><td>${esc(r.label)}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(pct(r.ratio))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(pct(r.realized))}<br><span style="color:var(--text-muted);font-size:0.8rem">${esc(r.note)}</span></td>
            <td style="font-family:'JetBrains Mono',monospace;color:#ef4444;font-weight:600">${esc(Math.round((1 - r.ratio) * 10000).toLocaleString('vi-VN'))}đ</td></tr>`;
    });
    const fair = bingo?.dice_fairness;
    el.innerHTML = html + '</tbody></table></div>' + (fair ? `<p style="color:var(--text-muted);margin-top:8px">Xúc xắc Bingo18 có công bằng không? Chi-square trên ${esc((bingo.draws * 3).toLocaleString('vi-VN'))} lần gieo: p=${esc(fair.p_value.toFixed(3))} (${fair.p_value < SIGNIFICANCE ? 'có dấu hiệu lệch' : 'không có bằng chứng lệch'}).</p>` : '');
    return rows.filter((r, i, all) => all.findIndex(x => x.game === r.game) === i);
}

function renderBankrollRisk(games) {
    const el = document.getElementById('insBankrollRisk');
    const note = document.getElementById('insBankrollNote');
    if (!el) return;
    const rows = (games || []).filter(g => g.bankroll_100_draws);
    if (!rows.length) {
        el.innerHTML = '<p style="color:var(--text-muted)">Chưa có dữ liệu mô phỏng rủi ro vốn.</p>';
        if (note) note.textContent = '';
        return;
    }
    const pct = v => (v * 100).toFixed(1) + '%';
    let html = `<div class="history-table"><table><thead><tr>
        <th>Loại hình</th><th>Kelly tối ưu</th><th>Xác suất lỗ ròng (100 kỳ)</th>
        <th>Xác suất cháy vốn</th><th>Trung vị vốn cuối</th><th>Khoảng 5% – 95%</th>
    </tr></thead><tbody>`;
    rows.forEach(g => {
        const b = g.bankroll_100_draws;
        const kelly = g.kelly_fraction ?? 0;
        html += `<tr>
            <td><strong>${esc(g.name)}</strong></td>
            <td style="font-family:'JetBrains Mono',monospace">${esc((kelly * 100).toFixed(2))}%</td>
            <td style="font-family:'JetBrains Mono',monospace;color:#ef4444;font-weight:600">${esc(pct(b.prob_net_loss))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(pct(b.prob_ruin))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(formatBigVND(b.median_final_vnd))}</td>
            <td style="font-family:'JetBrains Mono',monospace">${esc(formatBigVND(b.p05_final_vnd))} – ${esc(formatBigVND(b.p95_final_vnd))}</td>
        </tr>`;
    });
    el.innerHTML = html + '</tbody></table></div>';
    if (note) {
        note.textContent = rows.every(g => (g.kelly_fraction ?? 0) === 0)
            ? 'Kelly = 0%: kỳ vọng sau thuế âm ở mức jackpot hiện tại, mức cược tối ưu toán học là 0đ.'
            : 'Kelly dương chỉ xuất hiện khi jackpot tích lũy vượt ngưỡng hòa vốn sau thuế và chia giải.';
    }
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

function erfcApprox(x) {
    const z = Math.abs(x);
    const t = 1 / (1 + 0.5 * z);
    const poly = t * Math.exp(
        -z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418
        + t * (-0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587
        + t * (-0.82215223 + t * 0.17087277))))))))
    );
    return x >= 0 ? poly : 2 - poly;
}

function isPrimeNum(val) {
    if (val < 2) return false;
    for (let d = 2; d * d <= val; d++) {
        if (val % d === 0) return false;
    }
    return true;
}

function parseBacktestTicketInput(game, rawText) {
    const spec = BACKTEST_SPECS[game];
    const parsed = String(rawText || '')
        .split(/[\s,;]+/)
        .map(s => s.trim())
        .filter(Boolean)
        .map(Number);
    if (!spec || parsed.some(n => !Number.isInteger(n) || n < 1 || n > spec.pool)) {
        return { error: `Các số phải là số nguyên trong khoảng 1..${spec?.pool ?? 55}.` };
    }
    const ticket = [...new Set(parsed)].sort((a, b) => a - b);
    if (ticket.length !== spec.pick) {
        return { error: `${spec.name} yêu cầu đúng ${spec.pick} số khác nhau.` };
    }
    return { spec, ticket };
}

function computeClientTicketProfile(pool, pick, ticket) {
    const sum = ticket.reduce((acc, n) => acc + n, 0);
    const expectedSum = Number((pick * (pool + 1) / 2).toFixed(2));
    const sumStdDev = Number(Math.sqrt((pick * (pool - pick) * (pool + 1)) / 12).toFixed(2));
    const sumZScore = sumStdDev > 0 ? Number(((sum - expectedSum) / sumStdDev).toFixed(3)) : 0;
    const midpoint = Math.floor(pool / 2);
    const oddCount = ticket.filter(n => n % 2 === 1).length;
    const highCount = ticket.filter(n => n > midpoint).length;
    const primes = ticket.filter(n => isPrimeNum(n));
    const diffs = ticket.slice(1).map((n, idx) => n - ticket[idx]);
    const consecutivePairs = diffs.filter(d => d === 1).length;
    const isArith = pick >= 3 && new Set(diffs).size === 1;
    const distinctDecades = new Set(ticket.map(n => Math.floor((n - 1) / 10))).size;
    const distinctLastDigits = new Set(ticket.map(n => n % 10)).size;
    const birthdayBalls = ticket.filter(n => n <= 31).length;

    const warnings = [];
    if (isArith) warnings.push(`Dãy cấp số cộng cách đều (bước ${diffs[0]}), dễ trùng nhiều người chơi.`);
    if (birthdayBalls === pick && pool >= 45) warnings.push('Toàn bộ số <= 31 (nhóm ngày sinh), dễ phải chia giải.');
    if (consecutivePairs >= 2) warnings.push(`Có ${consecutivePairs} cặp số liên tiếp trong cùng vé.`);
    if (oddCount === 0 || oddCount === pick) warnings.push('Toàn bộ là số lẻ hoặc toàn số chẵn.');
    if (highCount === 0 || highCount === pick) warnings.push(`Toàn bộ nằm trong nửa ${highCount === pick ? 'trên' : 'dưới'} (ngưỡng ${midpoint}).`);
    if (distinctDecades === 1) warnings.push('Tất cả các số dồn vào cùng một nhóm chục.');

    let crowdingRisk = 'low';
    if (isArith || (birthdayBalls === pick && pool >= 45) || consecutivePairs >= 3) {
        crowdingRisk = 'high';
    } else if (oddCount === 0 || oddCount === pick || highCount === 0 || highCount === pick || distinctDecades === 1 || consecutivePairs === 2) {
        crowdingRisk = 'medium';
    }

    return {
        pool,
        pick,
        ticket,
        sum,
        expected_sum: expectedSum,
        sum_std_dev: sumStdDev,
        sum_z_score: sumZScore,
        spread: ticket[ticket.length - 1] - ticket[0],
        odd_count: oddCount,
        even_count: pick - oddCount,
        high_midpoint: midpoint,
        high_count: highCount,
        low_count: pick - highCount,
        prime_count: primes.length,
        consecutive_pairs: consecutivePairs,
        distinct_decades: distinctDecades,
        distinct_last_digits: distinctLastDigits,
        birthday_balls_count: birthdayBalls,
        crowding_risk: crowdingRisk,
        crowding_warnings: warnings,
    };
}

function renderTicketProfileCard(out, profile) {
    if (!out || !profile) return;
    const riskColor =
        profile.crowding_risk === 'high' ? '#ef4444' : profile.crowding_risk === 'medium' ? '#f59e0b' : '#10b981';
    const pctText = profile.sum_historical_percentile != null
        ? ` · Bách phân vị lịch sử: ${esc(profile.sum_historical_percentile)}%`
        : '';
    const warningsHtml = (profile.crowding_warnings || []).length
        ? `<p style="margin-top:6px;color:${riskColor}">${profile.crowding_warnings.map(w => `• ${esc(w)}`).join(' ')}</p>`
        : '<p style="margin-top:6px;color:#10b981">Cấu trúc vé phân bổ cân bằng (không rơi vào mẫu dễ trùng đám đông).</p>';

    out.innerHTML = `<div class="history-table"><table><thead><tr>
        <th>Tổng (Kỳ vọng)</th><th>Lẻ / Chẵn</th><th>Cao / Thấp</th><th>Nguyên tố</th><th>Liên tiếp</th><th>Nhóm chục / Đuôi số</th><th>Rủi ro trùng vé</th>
    </tr></thead><tbody><tr>
        <td style="font-family:'JetBrains Mono',monospace">${esc(profile.sum)} (${esc(profile.expected_sum)}, z=${esc(profile.sum_z_score)})${pctText}</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(profile.odd_count)}L / ${esc(profile.even_count)}C</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(profile.high_count)}C / ${esc(profile.low_count)}T</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(profile.prime_count)}</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(profile.consecutive_pairs)}</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(profile.distinct_decades)} chục · ${esc(profile.distinct_last_digits)} đuôi</td>
        <td style="font-family:'JetBrains Mono',monospace;color:${riskColor};font-weight:600">${esc(String(profile.crowding_risk).toUpperCase())}</td>
    </tr></tbody></table></div>${warningsHtml}`;
}

function initTicketBacktester() {
    const btnRun = document.getElementById('btnRunBacktest');
    const btnRand = document.getElementById('btnRandomBacktest');
    const btnHot = document.getElementById('btnHotBacktest');
    const btnCold = document.getElementById('btnColdBacktest');
    const btnOverdue = document.getElementById('btnOverdueBacktest');
    const btnBalanced = document.getElementById('btnBalancedBacktest');
    const btnSpread = document.getElementById('btnSpreadBacktest');
    const btnHotPair = document.getElementById('btnHotPairBacktest');
    const btnPrimeMix = document.getElementById('btnPrimeMixBacktest');
    const btnBellSum = document.getElementById('btnBellSumBacktest');
    const btnNoAdjacent = document.getElementById('btnNoAdjacentBacktest');
    const btnDistinctEndings = document.getElementById('btnDistinctEndingsBacktest');
    const btnHighLow = document.getElementById('btnHighLowBacktest');
    const btnWideSpan = document.getElementById('btnWideSpanBacktest');
    const btnAltParity = document.getElementById('btnAlternatingParityBacktest');
    const btnZeroPrime = document.getElementById('btnZeroPrimeBacktest');
    const btnFourZones = document.getElementById('btnFourZonesBacktest');
    const btnHotTriplet = document.getElementById('btnHotTripletBacktest');
    const btnDistinctRoots = document.getElementById('btnDistinctRootsBacktest');
    const gameSel = document.getElementById('btGameSelect');
    const input = document.getElementById('btNumbersInput');
    if (!btnRun || !btnRand || !gameSel || !input) return;

    if (BACKTEST_SPECS[currentGame] && !input.value.trim()) {
        gameSel.value = currentGame;
    }
    if (btnRun.dataset.bound === '1') return;
    btnRun.dataset.bound = '1';

    btnRand.addEventListener('click', () => {
        const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
        const picked = new Set();
        while (picked.size < spec.pick) {
            picked.add(Math.floor(Math.random() * spec.pool) + 1);
        }
        input.value = [...picked].sort((a, b) => a - b).join(', ');
    });

    if (btnHot) {
        btnHot.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
            const recent = (Array.isArray(history) ? history : history?.draws || [])
                .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                .filter(d => d.length >= spec.drawn)
                .slice(0, 100);

            let picked = [];
            if (recent.length > 0) {
                const counts = new Map();
                for (const d of recent) {
                    for (const num of d) {
                        if (num >= 1 && num <= spec.pool) {
                            counts.set(num, (counts.get(num) || 0) + 1);
                        }
                    }
                }
                picked = Array.from({ length: spec.pool }, (_, i) => ({ num: i + 1, count: counts.get(i + 1) || 0 }))
                    .sort((a, b) => (b.count - a.count) || (a.num - b.num))
                    .slice(0, spec.pick)
                    .map(r => r.num)
                    .sort((a, b) => a - b);
            } else {
                const gaps = await fetchJSON(`/api/gaps/${encodeURIComponent(game)}`);
                if (Array.isArray(gaps?.most_frequent) && gaps.most_frequent.length >= spec.pick) {
                    picked = gaps.most_frequent
                        .slice(0, spec.pick)
                        .map(r => r.number)
                        .sort((a, b) => a - b);
                }
            }

            if (picked.length === spec.pick) {
                input.value = picked.join(', ');
                await runClientTicketBacktest();
            }
        });
    }

    if (btnCold) {
        btnCold.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            let picked = [];
            try {
                const gaps = await fetchJSON(`/api/gaps/${encodeURIComponent(game)}`);
                if (Array.isArray(gaps?.numbers) && gaps.numbers.length >= spec.pick) {
                    picked = [...gaps.numbers]
                        .sort((a, b) => (a.count - b.count) || (a.number - b.number))
                        .slice(0, spec.pick)
                        .map(r => r.number)
                        .sort((a, b) => a - b);
                }
            } catch (_) {
                // fallback to static JSON below
            }

            if (picked.length < spec.pick) {
                const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
                const recent = (Array.isArray(history) ? history : history?.draws || [])
                    .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                    .filter(d => d.length >= spec.drawn)
                    .slice(0, 100);
                if (recent.length > 0) {
                    const counts = new Map();
                    for (const d of recent) {
                        for (const num of d) {
                            if (num >= 1 && num <= spec.pool) {
                                counts.set(num, (counts.get(num) || 0) + 1);
                            }
                        }
                    }
                    picked = Array.from({ length: spec.pool }, (_, i) => ({ num: i + 1, count: counts.get(i + 1) || 0 }))
                        .sort((a, b) => (a.count - b.count) || (a.num - b.num))
                        .slice(0, spec.pick)
                        .map(r => r.num)
                        .sort((a, b) => a - b);
                }
            }

            if (picked.length === spec.pick) {
                input.value = picked.join(', ');
                await runClientTicketBacktest();
            }
        });
    }

    if (btnOverdue) {
        btnOverdue.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
            const draws = (Array.isArray(history) ? history : history?.draws || [])
                .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                .filter(d => d.length >= spec.drawn);

            let picked = [];
            if (draws.length > 0) {
                const lastSeen = new Map();
                for (let gap = 0; gap < draws.length; gap++) {
                    for (const num of draws[gap]) {
                        if (num >= 1 && num <= spec.pool && !lastSeen.has(num)) {
                            lastSeen.set(num, gap);
                        }
                    }
                }
                const ranked = Array.from({ length: spec.pool }, (_, i) => {
                    const num = i + 1;
                    return { num, gap: lastSeen.has(num) ? lastSeen.get(num) : draws.length };
                }).sort((a, b) => (b.gap - a.gap) || (a.num - b.num));
                picked = ranked.slice(0, spec.pick).map(r => r.num).sort((a, b) => a - b);
            } else {
                const gaps = await fetchJSON(`/api/gaps/${encodeURIComponent(game)}`);
                if (Array.isArray(gaps?.numbers) && gaps.numbers.length >= spec.pick) {
                    picked = [...gaps.numbers]
                        .sort((a, b) => (b.gap_draws - a.gap_draws) || (a.number - b.number))
                        .slice(0, spec.pick)
                        .map(r => r.number)
                        .sort((a, b) => a - b);
                }
            }

            if (picked.length === spec.pick) {
                input.value = picked.join(', ');
                await runClientTicketBacktest();
            }
        });
    }

    const sampleFrom = (poolArr, need) => {
        const copy = [...poolArr];
        for (let i = copy.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [copy[i], copy[j]] = [copy[j], copy[i]];
        }
        return copy.slice(0, Math.min(need, copy.length));
    };

    if (btnBalanced) {
        btnBalanced.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const mid = Math.floor(spec.pool / 2);
            const targetOdd = Math.floor(spec.pick / 2);
            const targetEven = Math.ceil(spec.pick / 2);
            const lowOdd = [];
            const highOdd = [];
            const lowEven = [];
            const highEven = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (n % 2 === 1) (n <= mid ? lowOdd : highOdd).push(n);
                else (n <= mid ? lowEven : highEven).push(n);
            }
            const oddLowNeed = Math.floor(targetOdd / 2);
            const evenLowNeed = Math.ceil(targetEven / 2);
            const picked = [
                ...sampleFrom(lowOdd, oddLowNeed),
                ...sampleFrom(highOdd, targetOdd - oddLowNeed),
                ...sampleFrom(lowEven, evenLowNeed),
                ...sampleFrom(highEven, targetEven - evenLowNeed),
            ].sort((a, b) => a - b);
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnSpread) {
        btnSpread.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const picked = [];
            for (let idx = 0; idx < spec.pick; idx++) {
                const start = Math.floor((idx * spec.pool) / spec.pick) + 1;
                const end = Math.floor(((idx + 1) * spec.pool) / spec.pick);
                const val = start + Math.floor(Math.random() * Math.max(1, end - start + 1));
                picked.push(val);
            }
            input.value = picked.sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnHotPair) {
        btnHotPair.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const selected = new Set();
            try {
                const pairsRes = await fetchJSON(`/api/pairs/${encodeURIComponent(game)}?top=25&limit=200`);
                if (Array.isArray(pairsRes?.top_pairs)) {
                    for (const row of pairsRes.top_pairs) {
                        for (const n of row?.pair || []) {
                            if (selected.size < spec.pick && n >= 1 && n <= spec.pool) {
                                selected.add(n);
                            }
                        }
                        if (selected.size >= spec.pick) break;
                    }
                }
            } catch (_) {
                // fallback to static JSON below
            }

            if (selected.size < spec.pick) {
                const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
                const recent = (Array.isArray(history) ? history : history?.draws || [])
                    .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                    .filter(d => d.length >= spec.drawn)
                    .slice(0, 120);
                const pairCounts = new Map();
                for (const d of recent) {
                    const uniq = [...new Set(d.filter(n => n >= 1 && n <= spec.pool))].sort((a, b) => a - b);
                    for (let i = 0; i < uniq.length; i++) {
                        for (let j = i + 1; j < uniq.length; j++) {
                            const key = `${uniq[i]}-${uniq[j]}`;
                            pairCounts.set(key, (pairCounts.get(key) || 0) + 1);
                        }
                    }
                }
                const ranked = [...pairCounts.entries()].sort((a, b) => b[1] - a[1]);
                for (const [key] of ranked) {
                    for (const part of key.split('-').map(Number)) {
                        if (selected.size < spec.pick) selected.add(part);
                    }
                    if (selected.size >= spec.pick) break;
                }
            }

            for (let n = 1; selected.size < spec.pick && n <= spec.pool; n++) {
                selected.add(n);
            }
            if (selected.size === spec.pick) {
                input.value = [...selected].sort((a, b) => a - b).join(', ');
                await runClientTicketBacktest();
            }
        });
    }

    if (btnPrimeMix) {
        const primeSet = new Set([
            2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79,
        ]);
        btnPrimeMix.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const primes = [];
            const composites = [];
            for (let n = 1; n <= spec.pool; n++) {
                (primeSet.has(n) ? primes : composites).push(n);
            }
            const primeNeed = Math.min(Math.max(2, Math.floor(spec.pick / 3)), primes.length);
            const picked = [
                ...sampleFrom(primes, primeNeed),
                ...sampleFrom(composites, spec.pick - primeNeed),
            ].sort((a, b) => a - b);
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnBellSum) {
        btnBellSum.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const expectedMean = (spec.pick * (spec.pool + 1)) / 2;
            const expectedStd = Math.sqrt((spec.pick * (spec.pool + 1) * (spec.pool - spec.pick)) / 12);
            const allNums = Array.from({ length: spec.pool }, (_, idx) => idx + 1);
            let bestTicket = sampleFrom(allNums, spec.pick);
            let bestDiff = Math.abs(bestTicket.reduce((a, b) => a + b, 0) - expectedMean);
            for (let attempt = 0; attempt < 60; attempt++) {
                const candidate = sampleFrom(allNums, spec.pick);
                const diff = Math.abs(candidate.reduce((a, b) => a + b, 0) - expectedMean);
                if (diff < bestDiff) {
                    bestTicket = candidate;
                    bestDiff = diff;
                }
                if (diff <= 0.5 * expectedStd) break;
            }
            input.value = bestTicket.sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnNoAdjacent) {
        btnNoAdjacent.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            // Bijection onto reduced domain ensures |a - b| >= 2 across all sorted picks.
            const reducedMax = spec.pool - spec.pick + 1;
            const pickedSet = new Set();
            while (pickedSet.size < spec.pick && reducedMax >= spec.pick) {
                pickedSet.add(Math.floor(Math.random() * reducedMax) + 1);
            }
            const ticket = pickedSet.size === spec.pick
                ? [...pickedSet].sort((a, b) => a - b).map((v, idx) => v + idx)
                : Array.from({ length: spec.pick }, (_, idx) => Math.min(spec.pool, 1 + idx * 2));
            input.value = ticket.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnDistinctEndings) {
        btnDistinctEndings.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const byDigit = Array.from({ length: 10 }, () => []);
            for (let n = 1; n <= spec.pool; n++) {
                byDigit[n % 10].push(n);
            }
            const chosenDigits = sampleFrom([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], Math.min(spec.pick, 10));
            const picked = [];
            for (const d of chosenDigits) {
                const bucket = byDigit[d];
                if (bucket.length > 0) {
                    picked.push(bucket[Math.floor(Math.random() * bucket.length)]);
                }
            }
            if (picked.length < spec.pick) {
                const chosenSet = new Set(picked);
                const extras = sampleFrom(
                    Array.from({ length: spec.pool }, (_, i) => i + 1).filter(n => !chosenSet.has(n)),
                    spec.pick - picked.length,
                );
                picked.push(...extras);
            }
            input.value = picked.sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnHighLow) {
        btnHighLow.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const midpoint = Math.floor(spec.pool / 2);
            const lows = Array.from({ length: midpoint }, (_, i) => i + 1);
            const highs = Array.from({ length: spec.pool - midpoint }, (_, i) => midpoint + i + 1);
            const lowNeed = Math.floor(spec.pick / 2);
            const picked = [
                ...sampleFrom(lows, lowNeed),
                ...sampleFrom(highs, spec.pick - lowNeed),
            ].sort((a, b) => a - b);
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnWideSpan) {
        btnWideSpan.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const edgeWidth = Math.max(1, Math.floor(spec.pool / (spec.pick + 1)));
            const lowCap = Math.min(edgeWidth, spec.pool - spec.pick + 1);
            const highFloor = Math.max(lowCap + spec.pick - 1, spec.pool - edgeWidth + 1);
            const first = Math.floor(Math.random() * lowCap) + 1;
            const last = highFloor + Math.floor(Math.random() * (spec.pool - highFloor + 1));
            const interior = [];
            for (let n = first + 1; n < last; n++) {
                interior.push(n);
            }
            const picked = [first, ...sampleFrom(interior, spec.pick - 2), last].sort((a, b) => a - b);
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnAltParity) {
        btnAltParity.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const binSize = spec.pool / spec.pick;
            const picked = [];
            for (let i = 0; i < spec.pick; i++) {
                const lo = Math.floor(i * binSize) + 1;
                const hi = i === spec.pick - 1 ? spec.pool : Math.floor((i + 1) * binSize);
                const wantOdd = i % 2 === 0 ? 1 : 0;
                const cands = [];
                for (let n = lo; n <= hi; n++) {
                    if (n % 2 === wantOdd) cands.push(n);
                }
                const choice = cands.length
                    ? cands[Math.floor(Math.random() * cands.length)]
                    : Math.min(spec.pool, lo);
                picked.push(choice);
            }
            input.value = picked.sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnZeroPrime) {
        btnZeroPrime.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const isPrimeNum = n => {
                if (n < 2) return false;
                if (n === 2 || n === 3) return true;
                if (n % 2 === 0 || n % 3 === 0) return false;
                for (let k = 5; k * k <= n; k += 6) {
                    if (n % k === 0 || n % (k + 2) === 0) return false;
                }
                return true;
            };
            const nonPrimes = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (!isPrimeNum(n)) nonPrimes.push(n);
            }
            const picked = sampleFrom(nonPrimes, spec.pick).sort((a, b) => a - b);
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnFourZones) {
        btnFourZones.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const base = Math.floor(spec.pool / 4);
            const rem = spec.pool % 4;
            const picked = [];
            let cur = 1;
            for (let z = 0; z < 4; z++) {
                const sz = base + (z < rem ? 1 : 0);
                picked.push(cur + Math.floor(Math.random() * sz));
                cur += sz;
            }
            const used = new Set(picked);
            const rest = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (!used.has(n)) rest.push(n);
            }
            const full = [...picked, ...sampleFrom(rest, Math.max(0, spec.pick - picked.length))]
                .slice(0, spec.pick)
                .sort((a, b) => a - b);
            input.value = full.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnHotTriplet) {
        btnHotTriplet.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const selected = new Set();
            try {
                const res = await fetchJSON(`/api/triplets/${encodeURIComponent(game)}?top=10&limit=300`);
                const list = Array.isArray(res?.top_triplets) ? res.top_triplets : [];
                if (list.length > 0) {
                    const pickIdx = Math.floor(Math.random() * Math.min(5, list.length));
                    for (const n of list[pickIdx]?.numbers || []) {
                        if (selected.size < spec.pick && n >= 1 && n <= spec.pool) {
                            selected.add(n);
                        }
                    }
                }
            } catch (_) {
                // fallback to local draw history below when static site runs offline
            }

            if (selected.size < 3) {
                try {
                    const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
                    const recent = (Array.isArray(history) ? history : history?.draws || [])
                        .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                        .filter(d => d.length >= spec.drawn)
                        .slice(0, 120);
                    const tripCounts = new Map();
                    for (const d of recent) {
                        const uniq = [...new Set(d.filter(n => n >= 1 && n <= spec.pool))].sort((a, b) => a - b);
                        for (let i = 0; i < uniq.length; i++) {
                            for (let j = i + 1; j < uniq.length; j++) {
                                for (let k = j + 1; k < uniq.length; k++) {
                                    const key = `${uniq[i]}-${uniq[j]}-${uniq[k]}`;
                                    tripCounts.set(key, (tripCounts.get(key) || 0) + 1);
                                }
                            }
                        }
                    }
                    const ranked = [...tripCounts.entries()].sort((a, b) => b[1] - a[1]);
                    if (ranked.length > 0) {
                        for (const n of ranked[0][0].split('-').map(Number)) {
                            if (selected.size < spec.pick) selected.add(n);
                        }
                    }
                } catch (_) {
                    // ignore offline fallback errors and fill uniformly below
                }
            }

            const remaining = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (!selected.has(n)) remaining.push(n);
            }
            const full = [...selected, ...sampleFrom(remaining, Math.max(0, spec.pick - selected.size))]
                .slice(0, spec.pick)
                .sort((a, b) => a - b);
            input.value = full.join(', ');
            await runClientTicketBacktest();
        });
    }

    if (btnDistinctRoots) {
        btnDistinctRoots.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const targetRoots = sampleFrom([1, 2, 3, 4, 5, 6, 7, 8, 9], Math.min(spec.pick, 9));
            const picked = [];
            const used = new Set();
            for (const root of targetRoots) {
                const candidates = [];
                for (let n = 1; n <= spec.pool; n++) {
                    if (!used.has(n) && (1 + ((n - 1) % 9)) === root) {
                        candidates.push(n);
                    }
                }
                if (candidates.length > 0) {
                    const chosen = candidates[Math.floor(Math.random() * candidates.length)];
                    picked.push(chosen);
                    used.add(chosen);
                }
            }
            const rest = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (!used.has(n)) rest.push(n);
            }
            const full = [...picked, ...sampleFrom(rest, Math.max(0, spec.pick - picked.length))]
                .slice(0, spec.pick)
                .sort((a, b) => a - b);
            input.value = full.join(', ');
            await runClientTicketBacktest();
        });
    }

    const wireSubsetMixPreset = (btnId, buildSet) => {
        const btn = document.getElementById(btnId);
        if (!btn) return;
        btn.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const targetSet = buildSet(spec.pool);
            const preferred = [];
            const others = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (targetSet.has(n)) preferred.push(n);
                else others.push(n);
            }
            const chosenPreferred = sampleFrom(preferred, Math.min(2, preferred.length, spec.pick));
            const chosenRest = sampleFrom(others, Math.max(0, spec.pick - chosenPreferred.length));
            const full = [...chosenPreferred, ...chosenRest].slice(0, spec.pick).sort((a, b) => a - b);
            input.value = full.join(', ');
            await runClientTicketBacktest();
        });
    };

    wireSubsetMixPreset('btnSquareMixBacktest', (pool) => {
        const set = new Set();
        for (let r = 1; r * r <= pool; r++) set.add(r * r);
        return set;
    });

    wireSubsetMixPreset('btnFibonacciMixBacktest', (pool) => {
        const set = new Set();
        let a = 1;
        let b = 2;
        while (a <= pool) {
            set.add(a);
            const next = a + b;
            a = b;
            b = next;
        }
        return set;
    });

    wireSubsetMixPreset('btnTriangularMixBacktest', (pool) => {
        const set = new Set();
        for (let k = 1; (k * (k + 1)) / 2 <= pool; k++) {
            set.add((k * (k + 1)) / 2);
        }
        return set;
    });

    wireSubsetMixPreset('btnPalindromeMixBacktest', (pool) => {
        const set = new Set();
        for (let n = 1; n <= pool; n++) {
            const s = String(n);
            if (s === s.split('').reverse().join('')) {
                set.add(n);
            }
        }
        return set;
    });

    wireSubsetMixPreset('btnTwinPrimeMixBacktest', (pool) => {
        const set = new Set();
        for (let n = 3; n <= pool; n++) {
            if (
                isPrimeNum(n) &&
                ((n - 2 >= 2 && isPrimeNum(n - 2)) || (n + 2 <= pool && isPrimeNum(n + 2)))
            ) {
                set.add(n);
            }
        }
        return set;
    });

    wireSubsetMixPreset('btnHarshadMixBacktest', (pool) => {
        const set = new Set();
        for (let n = 1; n <= pool; n++) {
            const s = String(n).split('').reduce((acc, ch) => acc + Number(ch), 0);
            if (s > 0 && n % s === 0) {
                set.add(n);
            }
        }
        return set;
    });

    wireSubsetMixPreset('btnSemiprimeMixBacktest', (pool) => {
        const set = new Set();
        for (let n = 4; n <= pool; n++) {
            for (let d = 2; d * d <= n; d++) {
                if (n % d === 0) {
                    if (isPrimeNum(d) && isPrimeNum(n / d)) {
                        set.add(n);
                    }
                    break;
                }
            }
        }
        return set;
    });

    wireSubsetMixPreset('btnAbundantMixBacktest', (pool) => {
        const set = new Set();
        for (let n = 12; n <= pool; n++) {
            let sum = 1;
            for (let d = 2; d * d <= n; d++) {
                if (n % d === 0) {
                    sum += d;
                    if (d * d !== n) {
                        sum += n / d;
                    }
                }
            }
            if (sum > n) {
                set.add(n);
            }
        }
        return set;
    });

    wireSubsetMixPreset('btnPentagonalMixBacktest', (pool) => {
        const set = new Set();
        for (let k = 1; (k * (3 * k - 1)) / 2 <= pool; k++) {
            set.add((k * (3 * k - 1)) / 2);
        }
        return set;
    });

    wireSubsetMixPreset('btnTetrahedralMixBacktest', (pool) => {
        const set = new Set();
        for (let k = 1; (k * (k + 1) * (k + 2)) / 6 <= pool; k++) {
            set.add((k * (k + 1) * (k + 2)) / 6);
        }
        return set;
    });

    wireSubsetMixPreset('btnCubeMixBacktest', (pool) => {
        const set = new Set();
        for (let k = 1; k * k * k <= pool; k++) {
            set.add(k * k * k);
        }
        return set;
    });

    const polygonalNumbersUpTo = (pool, sides) => {
        const set = new Set();
        for (let k = 1; (k * ((sides - 2) * k - (sides - 4))) / 2 <= pool; k++) {
            set.add((k * ((sides - 2) * k - (sides - 4))) / 2);
        }
        return set;
    };

    wireSubsetMixPreset('btnHexagonalMixBacktest', (pool) => polygonalNumbersUpTo(pool, 6));
    wireSubsetMixPreset('btnHeptagonalMixBacktest', (pool) => polygonalNumbersUpTo(pool, 7));
    wireSubsetMixPreset('btnOctagonalMixBacktest', (pool) => polygonalNumbersUpTo(pool, 8));

    const btnWheel = document.getElementById('btnWheelOptimalBacktest');
    if (btnWheel) {
        btnWheel.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const candidateSize = Math.min(14, Math.max(spec.pick + 3, spec.pick + 1));
            const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
            const recent = (Array.isArray(history) ? history : history?.draws || [])
                .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                .filter(d => d.length >= spec.drawn)
                .slice(0, 120);
            const counts = new Map();
            for (const d of recent) {
                for (const n of d) {
                    if (n >= 1 && n <= spec.pool) counts.set(n, (counts.get(n) || 0) + 1);
                }
            }
            const ranked = [...counts.entries()]
                .sort((a, b) => (b[1] - a[1]) || (a[0] - b[0]))
                .map(([n]) => n);
            for (let n = 1; ranked.length < candidateSize && n <= spec.pool; n++) {
                if (!ranked.includes(n)) ranked.push(n);
            }
            const candidates = ranked.slice(0, candidateSize).sort((a, b) => a - b);
            let pickedTicket = candidates.slice(0, spec.pick);
            try {
                const wheelRes = await fetchJSON(
                    `/api/wheel-coverage/${encodeURIComponent(game)}?numbers=${encodeURIComponent(candidates.join(','))}&guarantee=3&max_tickets=6`,
                );
                if (Array.isArray(wheelRes?.tickets) && wheelRes.tickets.length > 0) {
                    pickedTicket = wheelRes.tickets[0];
                }
            } catch (_) {
                // Static deployment fallback uses top balanced candidate slice.
            }
            input.value = pickedTicket.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnCarryover = document.getElementById('btnCarryoverMixBacktest');
    if (btnCarryover) {
        btnCarryover.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            let carryBall = null;
            try {
                const res = await fetchJSON(`/api/carryover/${encodeURIComponent(game)}?limit=300`);
                const list = Array.isArray(res?.top_repeat_balls) ? res.top_repeat_balls : [];
                const preferred = list.filter(item => item?.in_latest_draw && item.number >= 1 && item.number <= spec.pool);
                const poolList = preferred.length > 0 ? preferred : list.filter(item => item?.number >= 1 && item.number <= spec.pool);
                if (poolList.length > 0) {
                    carryBall = poolList[Math.floor(Math.random() * Math.min(5, poolList.length))].number;
                } else if (Array.isArray(res?.latest_draw) && res.latest_draw.length > 0) {
                    carryBall = res.latest_draw[Math.floor(Math.random() * res.latest_draw.length)];
                }
            } catch (_) {
                // Static deployment fallback reads local history below.
            }

            if (carryBall === null) {
                const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
                const draws = (Array.isArray(history) ? history : history?.draws || [])
                    .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
                    .filter(d => d.length >= spec.drawn);
                const latest = draws.length > 0 ? draws[draws.length - 1] : [];
                if (latest.length > 0) {
                    carryBall = latest[Math.floor(Math.random() * latest.length)];
                }
            }

            const selected = new Set();
            if (Number.isInteger(carryBall) && carryBall >= 1 && carryBall <= spec.pool) {
                selected.add(carryBall);
            }
            const restPool = [];
            for (let n = 1; n <= spec.pool; n++) {
                if (!selected.has(n)) restPool.push(n);
            }
            for (const n of sampleFrom(restPool, Math.max(0, spec.pick - selected.size))) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnBoundaryOptimal = document.getElementById('btnBoundaryOptimalBacktest');
    if (btnBoundaryOptimal) {
        btnBoundaryOptimal.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            let minBall = Math.max(1, Math.round((spec.pool + 1) / (spec.drawn + 1)));
            let maxBall = Math.min(spec.pool, Math.round((spec.drawn * (spec.pool + 1)) / (spec.drawn + 1)));
            try {
                const res = await fetchJSON(`/api/first-last/${encodeURIComponent(game)}?limit=300`);
                if (Number.isInteger(res?.modal_min_ball) && res.modal_min_ball >= 1 && res.modal_min_ball <= spec.pool) {
                    minBall = res.modal_min_ball;
                }
                if (Number.isInteger(res?.modal_max_ball) && res.modal_max_ball >= 1 && res.modal_max_ball <= spec.pool && res.modal_max_ball > minBall) {
                    maxBall = res.modal_max_ball;
                }
            } catch (_) {
                // Static deployment fallback uses theoretical expected boundary balls.
            }

            if (maxBall <= minBall) {
                minBall = 1;
                maxBall = spec.pool;
            }

            const selected = new Set([minBall, maxBall]);
            const interiorPool = [];
            for (let n = minBall + 1; n < maxBall; n++) {
                interiorPool.push(n);
            }
            const needInterior = Math.max(0, spec.pick - selected.size);
            if (interiorPool.length >= needInterior && needInterior > 0) {
                for (let idx = 1; idx <= needInterior; idx++) {
                    const pos = Math.min(
                        interiorPool.length - 1,
                        Math.floor((idx * interiorPool.length) / (needInterior + 1)),
                    );
                    selected.add(interiorPool[pos]);
                }
            }
            for (let n = minBall + 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMaxGapBalanced = document.getElementById('btnMaxGapBalancedBacktest');
    if (btnMaxGapBalanced) {
        btnMaxGapBalanced.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const maxPossible = Math.max(2, spec.pool - spec.pick + 1);
            let targetGap = Math.max(3, Math.min(maxPossible, Math.round(spec.pool / (spec.pick + 1)) + 4));
            try {
                const res = await fetchJSON(`/api/max-gap/${encodeURIComponent(game)}?limit=300`);
                if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= 2 && mid <= maxPossible) {
                        targetGap = mid;
                    }
                } else if (Number.isInteger(res?.mode_max_gap) && res.mode_max_gap >= 2 && res.mode_max_gap <= maxPossible) {
                    targetGap = res.mode_max_gap;
                }
            } catch (_) {
                // Static deployment fallback uses heuristic central max gap.
            }

            const smallStep = Math.max(1, Math.min(targetGap - 1, Math.floor((spec.pool - targetGap - 2) / Math.max(1, spec.pick - 2))));
            const span = targetGap + smallStep * Math.max(0, spec.pick - 2);
            let cur = Math.max(1, Math.min(spec.pool - span, Math.floor((spec.pool - span) / 2) + 1));
            const picked = [cur];
            const gapPos = Math.floor((spec.pick - 1) / 2);
            for (let i = 0; i < spec.pick - 1; i++) {
                cur += i === gapPos ? targetGap : smallStep;
                if (cur <= spec.pool && !picked.includes(cur)) {
                    picked.push(cur);
                }
            }
            const selected = new Set(picked);
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMinGapSpaced = document.getElementById('btnMinGapSpacedBacktest');
    if (btnMinGapSpaced) {
        btnMinGapSpaced.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const maxPossible = Math.max(1, Math.floor((spec.pool - 1) / Math.max(1, spec.pick - 1)));
            let targetMinGap = Math.min(maxPossible, 2);
            try {
                const res = await fetchJSON(`/api/min-gap/${encodeURIComponent(game)}?limit=500`);
                const cand = Number.isInteger(res?.mode_min_gap) && res.mode_min_gap >= 2
                    ? Number(res.mode_min_gap)
                    : Math.round(Number(res?.expected_min_gap || 2));
                if (Number.isFinite(cand) && cand >= 2) {
                    targetMinGap = Math.min(maxPossible, cand);
                }
            } catch (_) {
                // Static deployment fallback uses non-consecutive min_gap >= 2.
            }

            const start = Math.max(2, Math.min(spec.pool - (spec.pick - 1) * targetMinGap, 4));
            const endTarget = Math.min(spec.pool - 2, spec.pool - Math.max(2, Math.floor(spec.pool / 15)));
            const remainingGaps = Math.max(1, spec.pick - 2);
            const totalSpan = Math.max((spec.pick - 1) * targetMinGap, endTarget - start);
            const restSpan = Math.max(remainingGaps * targetMinGap, totalSpan - targetMinGap);
            const baseStep = Math.max(targetMinGap, Math.floor(restSpan / remainingGaps));
            const picked = [start];
            let cur = start + targetMinGap;
            if (cur <= spec.pool) picked.push(cur);
            for (let i = 0; i < spec.pick - 2; i++) {
                cur += baseStep;
                if (cur <= spec.pool && !picked.includes(cur)) {
                    picked.push(cur);
                }
            }
            const selected = new Set(picked);
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                const ok = [...selected].every((v) => Math.abs(v - n) >= targetMinGap);
                if (ok) selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnSpanBalanced = document.getElementById('btnSpanBalancedBacktest');
    if (btnSpanBalanced) {
        btnSpanBalanced.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSpan = Math.max(1, spec.pick - 1);
            const maxSpan = Math.max(minSpan, spec.pool - 1);
            let targetSpan = Math.max(
                minSpan,
                Math.min(maxSpan, Math.round(((spec.pick - 1) * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/span/${encodeURIComponent(game)}?limit=500`);
                if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minSpan && mid <= maxSpan) {
                        targetSpan = mid;
                    }
                } else if (Number.isFinite(res?.expected_span)) {
                    const rounded = Math.round(Number(res.expected_span));
                    if (rounded >= minSpan && rounded <= maxSpan) {
                        targetSpan = rounded;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact order-statistic expected span.
            }

            const firstBall = Math.max(
                1,
                Math.min(spec.pool - targetSpan, Math.floor((spec.pool - targetSpan) / 2) + 1),
            );
            const lastBall = firstBall + targetSpan;
            const selected = new Set([firstBall, lastBall]);
            const interiorNeeded = spec.pick - 2;
            for (let i = 1; i <= interiorNeeded; i++) {
                const candidate = Math.round(firstBall + (targetSpan * i) / (interiorNeeded + 1));
                if (candidate > firstBall && candidate < lastBall) {
                    selected.add(candidate);
                }
            }
            for (let n = firstBall + 1; n < lastBall && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMedianAnchor = document.getElementById('btnMedianAnchorBacktest');
    if (btnMedianAnchor) {
        btnMedianAnchor.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const slot = Math.max(1, Math.floor((spec.pick + 1) / 2));
            const minBall = slot;
            const maxBall = spec.pool - spec.pick + slot;
            let anchor = Math.max(
                minBall,
                Math.min(maxBall, Math.round((slot * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/median-ball/${encodeURIComponent(game)}?limit=500&slot=${slot}`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minBall && mid <= maxBall) {
                            anchor = mid;
                        }
                    } else if (Number.isFinite(res?.expected_ball)) {
                        const rounded = Math.round(Number(res.expected_ball));
                        if (rounded >= minBall && rounded <= maxBall) {
                            anchor = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact order-statistic expectation.
            }

            const lowerCount = slot - 1;
            const upperCount = spec.pick - slot;
            const selected = new Set([anchor]);
            for (let i = 1; i <= lowerCount; i++) {
                const candidate = Math.round((anchor * i) / (lowerCount + 1));
                if (candidate >= 1 && candidate < anchor) {
                    selected.add(candidate);
                }
            }
            for (let n = anchor - 1; n >= 1 && selected.size < lowerCount + 1; n--) {
                selected.add(n);
            }
            for (let i = 1; i <= upperCount; i++) {
                const candidate = Math.round(anchor + ((spec.pool - anchor + 1) * i) / (upperCount + 1));
                if (candidate > anchor && candidate <= spec.pool) {
                    selected.add(candidate);
                }
            }
            for (let n = anchor + 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnIqrBalanced = document.getElementById('btnIqrBalancedBacktest');
    if (btnIqrBalanced) {
        btnIqrBalanced.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const q1Slot = Math.max(1, Math.floor((spec.pick + 3) / 4));
            const q3Slot = Math.min(spec.pick, Math.max(q1Slot + 1, Math.floor((3 * spec.pick + 2) / 4)));
            const step = q3Slot - q1Slot;
            const minIqr = step;
            const maxIqr = spec.pool - spec.pick + step;
            let targetIqr = Math.max(
                minIqr,
                Math.min(maxIqr, Math.round((step * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/interquartile/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minIqr && mid <= maxIqr) {
                            targetIqr = mid;
                        }
                    } else if (Number.isFinite(res?.expected_iqr)) {
                        const rounded = Math.round(Number(res.expected_iqr));
                        if (rounded >= minIqr && rounded <= maxIqr) {
                            targetIqr = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact order-statistic expectation.
            }

            const q1Min = q1Slot;
            const q1Max = Math.max(q1Min, spec.pool - targetIqr - (spec.pick - q3Slot));
            const q1Ball = Math.max(q1Min, Math.min(q1Max, Math.round((spec.pool + 1 - targetIqr) / 2)));
            const q3Ball = q1Ball + targetIqr;

            const selected = new Set([q1Ball, q3Ball]);
            const lowerNeed = q1Slot - 1;
            const middleNeed = step - 1;
            const upperNeed = spec.pick - q3Slot;

            for (let i = 1; i <= lowerNeed; i++) {
                const cand = Math.round((q1Ball * i) / (lowerNeed + 1));
                if (cand >= 1 && cand < q1Ball) selected.add(cand);
            }
            for (let n = q1Ball - 1; n >= 1 && selected.size < 2 + lowerNeed; n--) {
                selected.add(n);
            }
            for (let i = 1; i <= middleNeed; i++) {
                const cand = Math.round(q1Ball + (targetIqr * i) / (middleNeed + 1));
                if (cand > q1Ball && cand < q3Ball) selected.add(cand);
            }
            for (let n = q1Ball + 1; n < q3Ball && selected.size < 2 + lowerNeed + middleNeed; n++) {
                selected.add(n);
            }
            for (let i = 1; i <= upperNeed; i++) {
                const cand = Math.round(q3Ball + ((spec.pool - q3Ball + 1) * i) / (upperNeed + 1));
                if (cand > q3Ball && cand <= spec.pool) selected.add(cand);
            }
            for (let n = q3Ball + 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnExtremesSum = document.getElementById('btnExtremesSumBacktest');
    if (btnExtremesSum) {
        btnExtremesSum.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSum = 1 + spec.pick;
            const maxSum = 2 * spec.pool - spec.pick + 1;
            let targetSum = Math.max(minSum, Math.min(maxSum, spec.pool + 1));
            try {
                const res = await fetchJSON(`/api/extremes-sum/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minSum && mid <= maxSum) {
                            targetSum = mid;
                        }
                    } else if (Number.isFinite(res?.expected_extremes_sum)) {
                        const rounded = Math.round(Number(res.expected_extremes_sum));
                        if (rounded >= minSum && rounded <= maxSum) {
                            targetSum = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[min + max] = pool + 1.
            }

            const aMin = Math.max(1, targetSum - spec.pool);
            const aMax = Math.max(aMin, Math.floor((targetSum - spec.pick + 1) / 2));
            const expectedMin = Math.round((spec.pool + 1) / (spec.pick + 1));
            const minBall = Math.max(aMin, Math.min(aMax, expectedMin));
            const maxBall = targetSum - minBall;
            const selected = new Set([minBall, maxBall]);
            const interiorNeed = spec.pick - 2;

            for (let i = 1; i <= interiorNeed; i++) {
                const cand = Math.round(minBall + ((maxBall - minBall) * i) / (interiorNeed + 1));
                if (cand > minBall && cand < maxBall) selected.add(cand);
            }
            for (let n = minBall + 1; n < maxBall && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnQuartileSum = document.getElementById('btnQuartileSumBacktest');
    if (btnQuartileSum) {
        btnQuartileSum.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const q1Slot = Math.max(1, Math.floor((spec.pick + 3) / 4));
            const q3Slot = Math.min(spec.pick, Math.max(q1Slot + 1, Math.floor((3 * spec.pick + 2) / 4)));
            const minSum = q1Slot + q3Slot;
            const maxSum = 2 * (spec.pool - spec.pick) + minSum;
            let targetSum = Math.max(
                minSum,
                Math.min(maxSum, Math.round(((q1Slot + q3Slot) * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/quartile-sum/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minSum && mid <= maxSum) {
                            targetSum = mid;
                        }
                    } else if (Number.isFinite(res?.expected_quartile_sum)) {
                        const rounded = Math.round(Number(res.expected_quartile_sum));
                        if (rounded >= minSum && rounded <= maxSum) {
                            targetSum = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[Q1 + Q3].
            }

            const aMin = Math.max(q1Slot, targetSum - (spec.pool - spec.pick + q3Slot));
            const aMax = Math.max(aMin, Math.floor((targetSum - (q3Slot - q1Slot)) / 2));
            const expectedQ1 = Math.round((q1Slot * (spec.pool + 1)) / (spec.pick + 1));
            const q1Val = Math.max(aMin, Math.min(aMax, expectedQ1));
            const q3Val = targetSum - q1Val;

            const lowerCount = q1Slot - 1;
            const midCount = q3Slot - q1Slot - 1;
            const upperCount = spec.pick - q3Slot;
            const selected = new Set([q1Val, q3Val]);

            for (let i = 1; i <= lowerCount; i++) {
                const cand = Math.round((q1Val * i) / (lowerCount + 1));
                if (cand >= 1 && cand < q1Val) selected.add(cand);
            }
            for (let n = q1Val - 1; n >= 1 && selected.size < lowerCount + 2; n--) {
                selected.add(n);
            }
            for (let i = 1; i <= midCount; i++) {
                const cand = Math.round(q1Val + ((q3Val - q1Val) * i) / (midCount + 1));
                if (cand > q1Val && cand < q3Val) selected.add(cand);
            }
            for (let n = q1Val + 1; n < q3Val && selected.size < lowerCount + midCount + 2; n++) {
                selected.add(n);
            }
            for (let i = 1; i <= upperCount; i++) {
                const cand = Math.round(q3Val + ((spec.pool - q3Val + 1) * i) / (upperCount + 1));
                if (cand > q3Val && cand <= spec.pool) selected.add(cand);
            }
            for (let n = q3Val + 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnTrimmedSum = document.getElementById('btnTrimmedSumBacktest');
    if (btnTrimmedSum) {
        btnTrimmedSum.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const interiorCount = Math.max(1, spec.pick - 2);
            const minPossible = (interiorCount * (interiorCount + 3)) / 2;
            const maxPossible = (interiorCount * (2 * spec.pool - interiorCount - 1)) / 2;
            let targetSum = Math.max(
                minPossible,
                Math.min(maxPossible, Math.round((interiorCount * (spec.pool + 1)) / 2)),
            );
            try {
                const res = await fetchJSON(`/api/trimmed-sum/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minPossible && mid <= maxPossible) {
                            targetSum = mid;
                        }
                    } else if (Number.isFinite(res?.expected_trimmed_sum)) {
                        const rounded = Math.round(Number(res.expected_trimmed_sum));
                        if (rounded >= minPossible && rounded <= maxPossible) {
                            targetSum = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[sum(interior)].
            }

            let minBall = Math.max(1, Math.round((spec.pool + 1) / (spec.pick + 1)));
            let maxBall = Math.min(spec.pool, Math.round((spec.pick * (spec.pool + 1)) / (spec.pick + 1)));
            while (maxBall - minBall < spec.pick - 1) {
                if (minBall > 1) minBall -= 1;
                if (maxBall - minBall < spec.pick - 1 && maxBall < spec.pool) maxBall += 1;
            }

            const interior = [];
            for (let i = 1; i <= interiorCount; i++) {
                interior.push(Math.round(minBall + ((maxBall - minBall) * i) / (interiorCount + 1)));
            }
            for (let i = 0; i < interior.length; i++) {
                const lowBound = i === 0 ? minBall + 1 : interior[i - 1] + 1;
                if (interior[i] < lowBound) interior[i] = lowBound;
            }
            for (let i = interior.length - 1; i >= 0; i--) {
                const highBound = i === interior.length - 1 ? maxBall - 1 : interior[i + 1] - 1;
                if (interior[i] > highBound) interior[i] = highBound;
            }

            let currentSum = interior.reduce((a, b) => a + b, 0);
            let guard = 0;
            while (currentSum !== targetSum && guard < 400) {
                guard += 1;
                let moved = false;
                if (currentSum < targetSum) {
                    for (let i = interior.length - 1; i >= 0; i--) {
                        const ceiling = i === interior.length - 1 ? maxBall - 1 : interior[i + 1] - 1;
                        if (interior[i] < ceiling) {
                            interior[i] += 1;
                            currentSum += 1;
                            moved = true;
                            if (currentSum === targetSum) break;
                        }
                    }
                    if (!moved && maxBall < spec.pool) {
                        maxBall += 1;
                        moved = true;
                    }
                } else {
                    for (let i = 0; i < interior.length; i++) {
                        const floor = i === 0 ? minBall + 1 : interior[i - 1] + 1;
                        if (interior[i] > floor) {
                            interior[i] -= 1;
                            currentSum -= 1;
                            moved = true;
                            if (currentSum === targetSum) break;
                        }
                    }
                    if (!moved && minBall > 1) {
                        minBall -= 1;
                        moved = true;
                    }
                }
                if (!moved) break;
            }

            const selected = new Set([minBall, ...interior, maxBall]);
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnInteriorSpan = document.getElementById('btnInteriorSpanBacktest');
    if (btnInteriorSpan) {
        btnInteriorSpan.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSpan = Math.max(1, spec.pick - 3);
            const maxSpan = Math.max(minSpan, spec.pool - 3);
            let targetSpan = Math.max(
                minSpan,
                Math.min(maxSpan, Math.round(((spec.pick - 3) * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/interior-span/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minSpan && mid <= maxSpan) {
                            targetSpan = mid;
                        }
                    } else if (Number.isFinite(res?.expected_interior_span)) {
                        const rounded = Math.round(Number(res.expected_interior_span));
                        if (rounded >= minSpan && rounded <= maxSpan) {
                            targetSpan = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[X_(k-1) - X_(2)].
            }

            const maxX2 = Math.max(2, spec.pool - 1 - targetSpan);
            const x2 = Math.max(2, Math.min(maxX2, Math.round((spec.pool + 1 - targetSpan) / 2)));
            const xkMinus1 = Math.min(spec.pool - 1, x2 + targetSpan);
            const x1 = Math.max(1, Math.min(x2 - 1, Math.round(x2 / 2)));
            const xk = Math.min(spec.pool, Math.max(xkMinus1 + 1, Math.round((xkMinus1 + spec.pool) / 2)));

            const selected = new Set([x1, x2, xkMinus1, xk]);
            const midNeed = Math.max(0, spec.pick - 4);
            for (let i = 1; i <= midNeed; i++) {
                const cand = Math.round(x2 + ((xkMinus1 - x2) * i) / (midNeed + 1));
                if (cand > x2 && cand < xkMinus1) selected.add(cand);
            }
            for (let n = x2 + 1; n < xkMinus1 && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnSecondExtremes = document.getElementById('btnSecondExtremesBacktest');
    if (btnSecondExtremes) {
        btnSecondExtremes.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSum = spec.pick + 1;
            const maxSum = 2 * spec.pool - spec.pick + 1;
            let targetSum = Math.max(minSum, Math.min(maxSum, spec.pool + 1));
            try {
                const res = await fetchJSON(`/api/second-extremes/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minSum && mid <= maxSum) {
                            targetSum = mid;
                        }
                    } else if (Number.isFinite(res?.expected_second_extremes_sum)) {
                        const rounded = Math.round(Number(res.expected_second_extremes_sum));
                        if (rounded >= minSum && rounded <= maxSum) {
                            targetSum = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[X_(2) + X_(k-1)] = N + 1.
            }

            const midNeed = Math.max(0, spec.pick - 4);
            let diff = Math.max(midNeed + 1, Math.round((spec.pool - 2) * 0.45));
            if ((targetSum - diff) % 2 !== 0) diff += 1;
            const maxFeasibleDiff = Math.min(targetSum - 4, 2 * (spec.pool - 1) - targetSum);
            if (diff > maxFeasibleDiff) {
                diff = maxFeasibleDiff - ((targetSum - maxFeasibleDiff) % 2);
            }
            const x2 = Math.max(2, Math.floor((targetSum - diff) / 2));
            const xkMinus1 = Math.min(spec.pool - 1, targetSum - x2);
            const x1 = Math.max(1, Math.min(x2 - 1, Math.round(x2 / 2)));
            const xk = Math.min(spec.pool, Math.max(xkMinus1 + 1, Math.round((xkMinus1 + spec.pool) / 2)));

            const selected = new Set([x1, x2, xkMinus1, xk]);
            for (let i = 1; i <= midNeed; i++) {
                const cand = Math.round(x2 + ((xkMinus1 - x2) * i) / (midNeed + 1));
                if (cand > x2 && cand < xkMinus1) selected.add(cand);
            }
            for (let n = x2 + 1; n < xkMinus1 && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnOuterGaps = document.getElementById('btnOuterGapsBacktest');
    if (btnOuterGaps) {
        btnOuterGaps.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minWingSum = 2;
            const maxWingSum = Math.max(2, spec.pool - spec.pick + 2);
            let targetWingSum = Math.max(
                minWingSum,
                Math.min(maxWingSum, Math.round((2 * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/outer-gaps/${encodeURIComponent(game)}?limit=500`);
                if (Number.isFinite(res?.expected_outer_gaps_sum)) {
                    const rounded = Math.round(Number(res.expected_outer_gaps_sum));
                    if (rounded >= minWingSum && rounded <= maxWingSum) {
                        targetWingSum = rounded;
                    }
                } else if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minWingSum && mid <= maxWingSum) {
                        targetWingSum = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[(X_(2)-X_(1)) + (X_(k)-X_(k-1))] = 2(N+1)/(k+1).
            }

            let x1 = Math.max(1, Math.round((spec.pool + 1) / (spec.pick + 1)));
            let xk = Math.min(spec.pool, spec.pool + 1 - x1);
            if (xk - x1 < targetWingSum + Math.max(1, spec.pick - 3)) {
                x1 = 1;
                xk = spec.pool;
            }
            const leftGap = Math.max(1, Math.floor(targetWingSum / 2));
            const rightGap = Math.max(1, targetWingSum - leftGap);
            let x2 = x1 + leftGap;
            let xkMinus1 = xk - rightGap;
            const minInteriorSpan = Math.max(1, spec.pick - 3);
            if (xkMinus1 - x2 < minInteriorSpan) {
                const deficit = minInteriorSpan - (xkMinus1 - x2);
                const shiftLeft = Math.min(Math.max(0, x2 - x1 - 1), Math.ceil(deficit / 2));
                x2 -= shiftLeft;
                xkMinus1 += Math.max(0, deficit - shiftLeft);
            }

            const selected = new Set([x1, x2, xkMinus1, xk]);
            const midNeed = Math.max(0, spec.pick - 4);
            for (let i = 1; i <= midNeed; i++) {
                const cand = Math.round(x2 + ((xkMinus1 - x2) * i) / (midNeed + 1));
                if (cand > x2 && cand < xkMinus1) selected.add(cand);
            }
            for (let n = x2 + 1; n < xkMinus1 && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnEdgeClearance = document.getElementById('btnEdgeClearanceBacktest');
    if (btnEdgeClearance) {
        btnEdgeClearance.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minClearance = 0;
            const maxClearance = Math.max(0, Math.floor((spec.pool - spec.pick) / 2));
            let targetClearance = Math.max(
                minClearance,
                Math.min(maxClearance, Math.max(1, Math.round((spec.pool - spec.pick) / (spec.pick + 1)))),
            );
            try {
                const res = await fetchJSON(`/api/edge-clearance/${encodeURIComponent(game)}?limit=500`);
                if (Number.isFinite(res?.expected_edge_clearance)) {
                    const rounded = Math.round(Number(res.expected_edge_clearance));
                    if (rounded >= minClearance && rounded <= maxClearance) {
                        targetClearance = rounded;
                    }
                } else if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minClearance && mid <= maxClearance) {
                        targetClearance = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected edge clearance estimate.
            }

            const x1 = Math.max(1, 1 + targetClearance);
            const xk = Math.min(spec.pool, spec.pool - targetClearance);
            const selected = new Set([x1, xk]);
            const interiorCount = Math.max(0, spec.pick - 2);
            for (let i = 1; i <= interiorCount; i++) {
                const cand = Math.round(x1 + ((xk - x1) * i) / (interiorCount + 1));
                if (cand > x1 && cand < xk) selected.add(cand);
            }
            for (let n = x1 + 1; n < xk && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnCenterAsymmetry = document.getElementById('btnCenterAsymmetryBacktest');
    if (btnCenterAsymmetry) {
        btnCenterAsymmetry.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minAsym = 0;
            const maxAsym = Math.max(0, spec.pool - spec.pick);
            let targetAsym = Math.max(
                minAsym,
                Math.min(maxAsym, Math.round((spec.pool + 1) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/center-asymmetry/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_center_asymmetry)) {
                    const rounded = Math.round(Number(res.expected_center_asymmetry));
                    if (rounded >= minAsym && rounded <= maxAsym) {
                        targetAsym = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minAsym && mid <= maxAsym) {
                        targetAsym = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected center-asymmetry estimate.
            }

            const targetSum = spec.pool + 1 + targetAsym;
            const minX1 = Math.max(1, targetSum - spec.pool);
            const maxX1 = Math.max(minX1, Math.floor((targetSum - (spec.pick - 1)) / 2));
            const x1 = Math.min(maxX1, minX1 + Math.floor((maxX1 - minX1) * 0.2));
            const xk = Math.min(spec.pool, targetSum - x1);
            const selected = new Set([x1, xk]);
            const interiorCount = Math.max(0, spec.pick - 2);
            for (let i = 1; i <= interiorCount; i++) {
                const cand = Math.round(x1 + ((xk - x1) * i) / (interiorCount + 1));
                if (cand > x1 && cand < xk) selected.add(cand);
            }
            for (let n = x1 + 1; n < xk && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnWingAsymmetry = document.getElementById('btnWingAsymmetryBacktest');
    if (btnWingAsymmetry) {
        btnWingAsymmetry.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minAsym = 0;
            const maxAsym = Math.max(0, spec.pool - spec.pick);
            let targetAsym = Math.max(
                minAsym,
                Math.min(maxAsym, Math.round((spec.pool - spec.pick) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/wing-asymmetry/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_wing_asymmetry)) {
                    const rounded = Math.round(Number(res.expected_wing_asymmetry));
                    if (rounded >= minAsym && rounded <= maxAsym) {
                        targetAsym = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minAsym && mid <= maxAsym) {
                        targetAsym = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected wing-asymmetry estimate.
            }

            const gLeft = Math.max(1, Math.min(2, Math.floor((spec.pool - spec.pick - targetAsym + 2) / 2)));
            const gRight = Math.max(1, Math.min(spec.pool - spec.pick + 2 - gLeft, gLeft + targetAsym));
            const x1 = 1 + Math.max(0, Math.floor((spec.pool - spec.pick + 1 - gLeft - gRight) / 2));
            const x2 = x1 + gLeft;
            const xPrev = Math.min(spec.pool - gRight, Math.max(x2 + Math.max(1, spec.pick - 3), spec.pool - x1 + 1 - gRight));
            const xLast = Math.min(spec.pool, xPrev + gRight);
            const selected = new Set([x1, x2, xPrev, xLast]);
            const interiorCount = Math.max(0, spec.pick - 4);
            for (let i = 1; i <= interiorCount; i++) {
                const cand = Math.round(x2 + ((xPrev - x2) * i) / (interiorCount + 1));
                if (cand > x2 && cand < xPrev) selected.add(cand);
            }
            for (let n = x2 + 1; n < xPrev && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMaxEdgeMargin = document.getElementById('btnMaxEdgeMarginBacktest');
    if (btnMaxEdgeMargin) {
        btnMaxEdgeMargin.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minMargin = 0;
            const maxMargin = Math.max(0, spec.pool - spec.pick);
            let targetMargin = Math.max(
                minMargin,
                Math.min(maxMargin, Math.round((1.5 * (spec.pool - spec.pick)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/max-edge-margin/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_margin)) {
                    const rounded = Math.round(Number(res.expected_margin));
                    if (rounded >= minMargin && rounded <= maxMargin) {
                        targetMargin = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.moderate_band) &&
                    res.moderate_band.length === 2
                ) {
                    const mid = Math.round((Number(res.moderate_band[0]) + Number(res.moderate_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minMargin && mid <= maxMargin) {
                        targetMargin = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses E[max(X_(1)-1, N-X_(k))] estimate.
            }

            const rightMargin = Math.max(
                0,
                Math.min(Math.floor(targetMargin / 2), spec.pool - spec.pick - targetMargin),
            );
            const x1 = Math.max(1, 1 + targetMargin);
            const xk = Math.min(spec.pool, spec.pool - rightMargin);
            const selected = new Set([x1, xk]);
            const interiorCount = Math.max(0, spec.pick - 2);
            for (let i = 1; i <= interiorCount; i++) {
                const cand = Math.round(x1 + ((xk - x1) * i) / (interiorCount + 1));
                if (cand > x1 && cand < xk) selected.add(cand);
            }
            for (let n = x1 + 1; n < xk && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    async function resolveOuterGapTarget(endpoint, expectedField, spec, minGap, maxGap, fallbackGap) {
        let targetGap = Math.max(minGap, Math.min(maxGap, fallbackGap));
        try {
            const base = endpoint.endsWith('/') ? endpoint : `${endpoint}/`;
            const res = await fetchJSON(`${base}${encodeURIComponent(gameSel.value)}?limit=500`);
            if (spec.pick === spec.drawn && Number.isFinite(res?.[expectedField])) {
                const rounded = Math.round(Number(res[expectedField]));
                if (rounded >= minGap && rounded <= maxGap) {
                    targetGap = rounded;
                }
            } else if (
                spec.pick === spec.drawn &&
                Array.isArray(res?.balanced_band) &&
                res.balanced_band.length === 2
            ) {
                const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                if (Number.isInteger(mid) && mid >= minGap && mid <= maxGap) {
                    targetGap = mid;
                }
            }
        } catch (_) {
            // Static deployment fallback uses combinatorial spacing estimate when API is offline.
        }
        return targetGap;
    }

    async function applyOuterWingGapPreset(spec, leftGap, rightGap, padDivisor) {
        const selected = new Set();
        if (spec.pick >= 4) {
            const spanRoom = Math.max(0, spec.pool - 1 - leftGap - rightGap - Math.max(0, spec.pick - 3));
            const pad = Math.floor(spanRoom / padDivisor);
            const x1 = 1 + pad;
            const x2 = x1 + leftGap;
            const xk = spec.pool - pad;
            const xPrev = xk - rightGap;
            selected.add(x1);
            selected.add(x2);
            selected.add(xPrev);
            selected.add(xk);

            const interiorNeed = spec.pick - 4;
            for (let i = 1; i <= interiorNeed; i++) {
                const pick = Math.round(x2 + (i * (xPrev - x2)) / (interiorNeed + 1));
                if (pick > x2 && pick < xPrev) {
                    selected.add(pick);
                }
            }
            for (let n = x2 + 1; n < xPrev && selected.size < spec.pick; n++) {
                selected.add(n);
            }
        }
        for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
            selected.add(n);
        }
        input.value = [...selected].sort((a, b) => a - b).join(', ');
        await runClientTicketBacktest();
    }

    const btnMinOuterGap = document.getElementById('btnMinOuterGapBacktest');
    if (btnMinOuterGap) {
        btnMinOuterGap.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minGap = 1;
            const maxGap = Math.max(1, 1 + Math.floor((spec.pool - spec.pick) / 2));
            const targetGap = await resolveOuterGapTarget(
                '/api/min-outer-gap/',
                'expected_min_outer_gap',
                spec,
                minGap,
                maxGap,
                Math.round((spec.pool - spec.pick) / (spec.pick + 2)),
            );
            await applyOuterWingGapPreset(spec, targetGap, targetGap, 3);
        });
    }

    const btnMaxOuterGap = document.getElementById('btnMaxOuterGapBacktest');
    if (btnMaxOuterGap) {
        btnMaxOuterGap.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minGap = 1;
            const maxGap = Math.max(1, spec.pool - spec.pick + 1);
            const targetGap = await resolveOuterGapTarget(
                '/api/max-outer-gap/',
                'expected_max_outer_gap',
                spec,
                minGap,
                maxGap,
                Math.round(((spec.pool - spec.pick) / (spec.pick + 1)) * 1.5),
            );
            const rightCap = Math.max(1, spec.pool - 1 - targetGap - Math.max(0, spec.pick - 3));
            const rightGap = Math.max(1, Math.min(targetGap, Math.round(targetGap * 0.6), rightCap));
            await applyOuterWingGapPreset(spec, targetGap, rightGap, 4);
        });
    }

    const btnSecondCenterAsymmetry = document.getElementById('btnSecondCenterAsymmetryBacktest');
    if (btnSecondCenterAsymmetry) {
        btnSecondCenterAsymmetry.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minAsym = 0;
            const maxAsym = Math.max(0, spec.pool - spec.pick);
            const targetAsym = await resolveOuterGapTarget(
                '/api/second-center-asymmetry/',
                'expected_second_center_asymmetry',
                spec,
                minAsym,
                maxAsym,
                Math.round((spec.pool + 1) / (spec.pick + 1)),
            );

            const targetSum = spec.pool + 1 + targetAsym;
            const minX2 = Math.max(2, targetSum - (spec.pool - 1));
            const maxX2 = Math.max(minX2, Math.floor((targetSum - Math.max(1, spec.pick - 3)) / 2));
            const x2 = Math.min(maxX2, minX2 + Math.floor((maxX2 - minX2) * 0.25));
            const xPrev = Math.min(spec.pool - 1, Math.max(x2 + Math.max(1, spec.pick - 3), targetSum - x2));
            const x1 = Math.max(1, Math.min(x2 - 1, Math.round(x2 / 2)));
            const xk = Math.min(spec.pool, Math.max(xPrev + 1, Math.round((xPrev + spec.pool) / 2)));
            const selected = new Set([x1, x2, xPrev, xk]);

            const interiorCount = Math.max(0, spec.pick - 4);
            for (let i = 1; i <= interiorCount; i++) {
                const cand = Math.round(x2 + ((xPrev - x2) * i) / (interiorCount + 1));
                if (cand > x2 && cand < xPrev) {
                    selected.add(cand);
                }
            }
            for (let n = x2 + 1; n < xPrev && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    function fillTicketAroundSubedges(spec, x2, xPrev) {
        const x1 = Math.max(1, Math.min(x2 - 1, Math.round(x2 / 2)));
        const xk = Math.min(spec.pool, Math.max(xPrev + 1, Math.round((xPrev + spec.pool) / 2)));
        const selected = new Set([x1, x2, xPrev, xk]);

        const interiorCount = Math.max(0, spec.pick - 4);
        for (let i = 1; i <= interiorCount; i++) {
            const cand = Math.round(x2 + ((xPrev - x2) * i) / (interiorCount + 1));
            if (cand > x2 && cand < xPrev) {
                selected.add(cand);
            }
        }
        for (let n = x2 + 1; n < xPrev && selected.size < spec.pick; n++) {
            selected.add(n);
        }
        for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
            selected.add(n);
        }
        return [...selected].sort((a, b) => a - b).join(', ');
    }

    const btnSecondEdgeClearance = document.getElementById('btnSecondEdgeClearanceBacktest');
    if (btnSecondEdgeClearance) {
        btnSecondEdgeClearance.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minClearance = 1;
            const maxClearance = Math.max(1, Math.floor((spec.pool - spec.pick + 2) / 2));
            const targetClearance = await resolveOuterGapTarget(
                '/api/second-edge-clearance/',
                'expected_second_edge_clearance',
                spec,
                minClearance,
                maxClearance,
                Math.max(1, Math.min(maxClearance, Math.round(((spec.pool - spec.pick) * 2) / (spec.pick + 1)))),
            );

            const x2 = Math.max(2, 1 + targetClearance);
            const xPrev = Math.min(spec.pool - 1, Math.max(x2 + Math.max(1, spec.pick - 3), spec.pool - targetClearance));
            input.value = fillTicketAroundSubedges(spec, x2, xPrev);
            await runClientTicketBacktest();
        });
    }

    const btnSecondEdgeMargin = document.getElementById('btnSecondEdgeMarginBacktest');
    if (btnSecondEdgeMargin) {
        btnSecondEdgeMargin.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minMargin = 1;
            const maxMargin = Math.max(1, spec.pool - spec.pick + 1);
            const targetMargin = await resolveOuterGapTarget(
                '/api/second-edge-margin/',
                'expected_second_edge_margin',
                spec,
                minMargin,
                maxMargin,
                Math.max(1, Math.min(maxMargin, Math.round((3 * (spec.pool - spec.pick)) / (spec.pick + 1)))),
            );

            const x2 = Math.max(2, Math.min(spec.pool - spec.pick + 2, 1 + targetMargin));
            const xPrev = Math.min(
                spec.pool - 1,
                Math.max(x2 + Math.max(1, spec.pick - 3), spec.pool - targetMargin),
            );
            input.value = fillTicketAroundSubedges(spec, x2, xPrev);
            await runClientTicketBacktest();
        });
    }

    const btnInnerGaps = document.getElementById('btnInnerGapsBacktest');
    if (btnInnerGaps) {
        btnInnerGaps.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minInnerGap = 2;
            const maxInnerGap = Math.max(2, spec.pool - spec.pick + 2);
            const targetInnerGap = await resolveOuterGapTarget(
                '/api/inner-gaps/',
                'expected_inner_gaps',
                spec,
                minInnerGap,
                maxInnerGap,
                Math.max(2, Math.min(maxInnerGap, Math.round((2 * (spec.pool + 1)) / (spec.pick + 1)))),
            );

            const selected = new Set();
            if (spec.pick >= 5) {
                const gL = Math.max(1, Math.floor(targetInnerGap / 2));
                const gR = Math.max(1, targetInnerGap - gL);
                const middleCount = Math.max(0, spec.pick - 5);
                const slack = Math.max(0, (spec.pool - spec.pick) - (gL + gR - 2));
                const edgeRoom = Math.floor(slack / 5);
                const x1 = 1 + edgeRoom;
                const x2 = x1 + 1 + edgeRoom;
                const x3 = x2 + gL;
                const xPrev2 = Math.min(
                    spec.pool - 2 - gR,
                    Math.max(x3 + (spec.pick === 5 ? 0 : 1 + middleCount), x3 + middleCount + (spec.pick === 5 ? 0 : 1 + edgeRoom)),
                );
                const xPrev1 = xPrev2 + gR;
                const xk = Math.min(spec.pool, Math.max(xPrev1 + 1, spec.pool - edgeRoom));

                for (const v of [x1, x2, x3, xPrev2, xPrev1, xk]) {
                    if (v >= 1 && v <= spec.pool) selected.add(v);
                }
                const coreNeed = Math.max(0, spec.pick - 6);
                for (let i = 1; i <= coreNeed; i++) {
                    const pick = Math.round(x3 + (i * (xPrev2 - x3)) / (coreNeed + 1));
                    if (pick > x3 && pick < xPrev2) selected.add(pick);
                }
                for (let n = x3 + 1; n < xPrev2 && selected.size < spec.pick; n++) {
                    selected.add(n);
                }
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnShoulderAsymmetry = document.getElementById('btnShoulderAsymmetryBacktest');
    if (btnShoulderAsymmetry) {
        btnShoulderAsymmetry.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minAsym = 0;
            const maxAsym = Math.max(0, spec.pool - spec.pick);
            const targetAsym = await resolveOuterGapTarget(
                '/api/shoulder-asymmetry/',
                'expected_shoulder_asymmetry',
                spec,
                minAsym,
                maxAsym,
                Math.max(0, Math.min(maxAsym, Math.round((spec.pool + 1) / (spec.pick + 1)))),
            );

            const picked = [];
            if (spec.pick >= 5) {
                const rem = Math.max(0, (spec.pool - spec.pick) - targetAsym);
                const edge = Math.floor(rem / 4);
                const remAfterEdges = rem - 2 * edge;
                const wing = Math.floor(remAfterEdges / 4);
                const midExtra = remAfterEdges - 2 * wing;
                const x1 = 1 + edge;
                const x2 = x1 + 1 + wing;
                const x3 = x2 + 1 + targetAsym;
                picked.push(x1, x2, x3);

                const coreSteps = spec.pick - 5;
                const base = Math.floor(midExtra / coreSteps);
                const extra = midExtra % coreSteps;
                let cur = x3;
                for (let i = 0; i < coreSteps; i++) {
                    cur += 1 + base + (i < extra ? 1 : 0);
                    picked.push(cur);
                }
                const xPrev1 = cur + 1;
                const xk = xPrev1 + 1 + wing;
                picked.push(xPrev1, xk);
            } else {
                for (let n = 1; n <= spec.pick; n++) picked.push(n);
            }
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMinInnerGap = document.getElementById('btnMinInnerGapBacktest');
    if (btnMinInnerGap) {
        btnMinInnerGap.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minGap = spec.pick >= 3 ? 1 : 0;
            const maxGap = spec.pick >= 5
                ? Math.max(1, 1 + Math.floor((spec.pool - spec.pick) / 2))
                : 1;
            const fallback = Math.max(
                minGap,
                Math.min(maxGap, Math.round((spec.pool + 1) / (spec.pick + 2))),
            );
            const targetGap = await resolveOuterGapTarget(
                '/api/min-inner-gap/',
                'expected_min_inner_gap',
                spec,
                minGap,
                maxGap,
                fallback,
            );

            const picked = [];
            if (spec.pick >= 5) {
                const rem = Math.max(0, (spec.pool - spec.pick) - 2 * (targetGap - 1));
                const edge = Math.floor(rem / 4);
                const remAfterEdges = rem - 2 * edge;
                const coreSteps = spec.pick - 5;
                if (coreSteps === 0) {
                    const wing = Math.floor(remAfterEdges / 2);
                    const x1 = 1 + edge;
                    const x2 = x1 + 1 + wing;
                    const x3 = x2 + targetGap;
                    const x4 = x3 + targetGap;
                    const x5 = x4 + 1 + (remAfterEdges - wing);
                    picked.push(x1, x2, x3, x4, x5);
                } else {
                    const wing = Math.floor(remAfterEdges / 4);
                    const midExtra = remAfterEdges - 2 * wing;
                    const x1 = 1 + edge;
                    const x2 = x1 + 1 + wing;
                    const x3 = x2 + targetGap;
                    picked.push(x1, x2, x3);

                    const base = Math.floor(midExtra / coreSteps);
                    const extra = midExtra % coreSteps;
                    let cur = x3;
                    for (let i = 0; i < coreSteps; i++) {
                        cur += 1 + base + (i < extra ? 1 : 0);
                        picked.push(cur);
                    }
                    const xPrev1 = cur + targetGap;
                    const xk = xPrev1 + 1 + wing;
                    picked.push(xPrev1, xk);
                }
            } else {
                for (let n = 1; n <= spec.pick; n++) picked.push(n);
            }
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMaxInnerGap = document.getElementById('btnMaxInnerGapBacktest');
    if (btnMaxInnerGap) {
        btnMaxInnerGap.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minGap = spec.pick >= 3 ? 1 : 0;
            const maxGap = spec.pick >= 5 ? spec.pool - spec.pick + 1 : 1;
            const fallback = Math.max(
                minGap,
                Math.min(maxGap, Math.round((spec.pool + 1) / (spec.pick + 1))),
            );
            const targetGap = await resolveOuterGapTarget(
                '/api/max-inner-gap/',
                'expected_max_inner_gap',
                spec,
                minGap,
                maxGap,
                fallback,
            );

            const picked = [];
            if (spec.pick >= 5) {
                const gExtra = Math.max(0, targetGap - 1);
                const rem = Math.max(0, (spec.pool - spec.pick) - gExtra);
                const edge = Math.floor(rem / 4);
                const remAfterEdges = rem - 2 * edge;
                const coreSteps = spec.pick - 5;
                const wing = coreSteps > 0 ? Math.floor(remAfterEdges / 4) : Math.floor(remAfterEdges / 2);
                const midExtra = coreSteps > 0 ? (remAfterEdges - 2 * wing) : 0;

                const x1 = 1 + edge;
                const x2 = x1 + 1 + wing;
                const x3 = x2 + 1 + gExtra;
                picked.push(x1, x2, x3);

                let cur = x3;
                if (coreSteps > 0) {
                    const base = Math.floor(midExtra / coreSteps);
                    const extra = midExtra % coreSteps;
                    for (let i = 0; i < coreSteps; i++) {
                        cur += 1 + base + (i < extra ? 1 : 0);
                        picked.push(cur);
                    }
                }
                const xPrev1 = cur + 1;
                const xk = xPrev1 + 1 + wing;
                picked.push(xPrev1, xk);
            } else {
                for (let n = 1; n <= spec.pick; n++) picked.push(n);
            }
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnThirdEdgeClearance = document.getElementById('btnThirdEdgeClearanceBacktest');
    if (btnThirdEdgeClearance) {
        btnThirdEdgeClearance.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minClear = spec.pick >= 5 ? 2 : (spec.pick >= 3 ? 1 : 0);
            const maxClear = spec.pick >= 6
                ? Math.max(minClear, Math.floor((spec.pool - spec.pick + 4) / 2))
                : Math.max(minClear, Math.floor((spec.pool - 1) / 2));
            const fallback = Math.max(
                minClear,
                Math.min(maxClear, Math.round((3 * (spec.pool + 1)) / (spec.pick + 1)) - 1),
            );
            const targetClear = await resolveOuterGapTarget(
                '/api/third-edge-clearance/',
                'expected_third_edge_clearance',
                spec,
                minClear,
                maxClear,
                fallback,
            );

            const picked = [];
            if (spec.pick >= 6) {
                const x3 = targetClear + 1;
                const xkm2 = spec.pool - targetClear;
                const x1 = Math.max(1, Math.floor((x3 - 1) / 3));
                const x2 = Math.max(x1 + 1, Math.floor((2 * (x3 - 1)) / 3));
                picked.push(x1, x2, x3);

                const coreCount = spec.pick - 6;
                const avail = Math.max(0, xkm2 - x3 - 1 - coreCount);
                const base = Math.floor(avail / (coreCount + 1));
                const extra = avail % (coreCount + 1);
                let cur = x3;
                for (let i = 0; i < coreCount; i++) {
                    cur += 1 + base + (i < extra ? 1 : 0);
                    picked.push(cur);
                }

                const spanR = spec.pool - xkm2;
                const r1 = xkm2 + Math.max(1, Math.floor((spanR + 1) / 3));
                const r2 = Math.min(spec.pool, Math.max(r1 + 1, xkm2 + Math.floor((2 * (spanR + 1)) / 3)));
                picked.push(xkm2, r1, r2);
            } else if (spec.pick === 5) {
                const x3 = targetClear + 1;
                const x1 = Math.max(1, Math.floor((x3 - 1) / 3));
                const x2 = Math.max(x1 + 1, Math.floor((2 * (x3 - 1)) / 3));
                const spanR = spec.pool - x3;
                const x4 = x3 + Math.max(1, Math.floor((spanR + 1) / 3));
                const x5 = Math.min(spec.pool, Math.max(x4 + 1, x3 + Math.floor((2 * (spanR + 1)) / 3)));
                picked.push(x1, x2, x3, x4, x5);
            } else {
                for (let n = 1; n <= spec.pick; n++) picked.push(n);
            }
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnThirdEdgeMargin = document.getElementById('btnThirdEdgeMarginBacktest');
    if (btnThirdEdgeMargin) {
        btnThirdEdgeMargin.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minMargin = spec.pick >= 6
                ? 2
                : (spec.pick >= 3 ? Math.floor(spec.pool / 2) : Math.max(0, Math.floor(spec.pool / 2)));
            const maxMargin = spec.pick >= 6
                ? Math.max(minMargin, spec.pool - spec.pick + 2)
                : Math.max(minMargin, spec.pool - Math.min(3, spec.pick));
            const fallback = Math.max(
                minMargin,
                Math.min(maxMargin, Math.round(spec.pool - ((3 * (spec.pool + 1)) / (spec.pick + 1)))),
            );
            const targetMargin = await resolveOuterGapTarget(
                '/api/third-edge-margin/',
                'expected_third_edge_margin',
                spec,
                minMargin,
                maxMargin,
                fallback,
            );

            const picked = [];
            if (spec.pick >= 6) {
                const x3 = Math.min(spec.pool - spec.pick + 3, targetMargin + 1);
                const xkm2 = Math.min(spec.pool - 2, Math.max(x3 + spec.pick - 5, spec.pool - targetMargin));
                const x1 = Math.max(1, Math.floor((x3 - 1) / 3));
                const x2 = Math.max(x1 + 1, Math.floor((2 * (x3 - 1)) / 3));
                picked.push(x1, x2, x3);

                const coreCount = spec.pick - 6;
                const avail = Math.max(0, xkm2 - x3 - 1 - coreCount);
                const base = Math.floor(avail / (coreCount + 1));
                const extra = avail % (coreCount + 1);
                let cur = x3;
                for (let i = 0; i < coreCount; i++) {
                    cur += 1 + base + (i < extra ? 1 : 0);
                    picked.push(cur);
                }

                const spanR = spec.pool - xkm2;
                const r1 = xkm2 + Math.max(1, Math.floor((spanR + 1) / 3));
                const r2 = Math.min(spec.pool, Math.max(r1 + 1, xkm2 + Math.floor((2 * (spanR + 1)) / 3)));
                picked.push(xkm2, r1, r2);
            } else if (spec.pick === 5) {
                const x3 = Math.min(spec.pool - 2, Math.max(3, targetMargin + 1));
                const x1 = Math.max(1, Math.floor((x3 - 1) / 3));
                const x2 = Math.max(x1 + 1, Math.floor((2 * (x3 - 1)) / 3));
                const spanR = spec.pool - x3;
                const x4 = x3 + Math.max(1, Math.floor((spanR + 1) / 3));
                const x5 = Math.min(spec.pool, Math.max(x4 + 1, x3 + Math.floor((2 * (spanR + 1)) / 3)));
                picked.push(x1, x2, x3, x4, x5);
            } else {
                for (let n = 1; n <= spec.pick; n++) picked.push(n);
            }
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnThirdCenterAsymmetry = document.getElementById('btnThirdCenterAsymmetryBacktest');
    if (btnThirdCenterAsymmetry) {
        btnThirdCenterAsymmetry.addEventListener('click', async () => {
            const spec = BACKTEST_SPECS[gameSel.value] || BACKTEST_SPECS.power655;
            const minAsym = 0;
            const maxAsym = Math.max(0, spec.pool - spec.pick);
            const fallback = Math.max(
                minAsym,
                Math.min(maxAsym, Math.round((spec.pool + 1) / (spec.pick + 1))),
            );
            const targetAsym = await resolveOuterGapTarget(
                '/api/third-center-asymmetry/',
                'expected_third_center_asymmetry',
                spec,
                minAsym,
                maxAsym,
                fallback,
            );

            const picked = [];
            if (spec.pick >= 6) {
                const targetSum = spec.pool + 1 + targetAsym;
                const minX3 = Math.max(3, targetSum - (spec.pool - 2));
                const maxX3 = Math.min(
                    spec.pool - spec.pick + 3,
                    Math.floor((targetSum - Math.max(0, spec.pick - 5)) / 2),
                );
                const x3 = Math.min(maxX3, Math.max(minX3, Math.floor((minX3 + maxX3) / 2)));
                const xkm2 = Math.min(spec.pool - 2, Math.max(x3 + spec.pick - 5, targetSum - x3));
                const x1 = Math.max(1, Math.floor((x3 - 1) / 3));
                const x2 = Math.max(x1 + 1, Math.floor((2 * (x3 - 1)) / 3));
                picked.push(x1, x2, x3);

                const coreCount = spec.pick - 6;
                const avail = Math.max(0, xkm2 - x3 - 1 - coreCount);
                const base = Math.floor(avail / (coreCount + 1));
                const extra = avail % (coreCount + 1);
                let cur = x3;
                for (let i = 0; i < coreCount; i++) {
                    cur += 1 + base + (i < extra ? 1 : 0);
                    picked.push(cur);
                }

                const spanR = spec.pool - xkm2;
                const r1 = xkm2 + Math.max(1, Math.floor((spanR + 1) / 3));
                const r2 = Math.min(spec.pool, Math.max(r1 + 1, xkm2 + Math.floor((2 * (spanR + 1)) / 3)));
                picked.push(xkm2, r1, r2);
            } else if (spec.pick === 5) {
                const x3 = Math.min(spec.pool - 2, Math.max(3, Math.round((spec.pool + 1 + targetAsym) / 2)));
                const x1 = Math.max(1, Math.floor((x3 - 1) / 3));
                const x2 = Math.max(x1 + 1, Math.floor((2 * (x3 - 1)) / 3));
                const spanR = spec.pool - x3;
                const x4 = x3 + Math.max(1, Math.floor((spanR + 1) / 3));
                const x5 = Math.min(spec.pool, Math.max(x4 + 1, x3 + Math.floor((2 * (spanR + 1)) / 3)));
                picked.push(x1, x2, x3, x4, x5);
            } else {
                for (let n = 1; n <= spec.pick; n++) picked.push(n);
            }
            input.value = picked.join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnThirdExtremesSum = document.getElementById('btnThirdExtremesSumBacktest');
    if (btnThirdExtremesSum) {
        btnThirdExtremesSum.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSum = spec.pick + 1;
            const maxSum = 2 * spec.pool - spec.pick + 1;
            let targetSum = Math.max(minSum, Math.min(maxSum, spec.pool + 1));
            try {
                const res = await fetchJSON(`/api/third-extremes-sum/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn) {
                    if (Array.isArray(res?.balanced_band) && res.balanced_band.length === 2) {
                        const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                        if (Number.isInteger(mid) && mid >= minSum && mid <= maxSum) {
                            targetSum = mid;
                        }
                    } else if (Number.isFinite(res?.expected_third_extremes_sum)) {
                        const rounded = Math.round(Number(res.expected_third_extremes_sum));
                        if (rounded >= minSum && rounded <= maxSum) {
                            targetSum = rounded;
                        }
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact E[X_(3) + X_(k-2)] = N + 1.
            }

            const midNeed = Math.max(0, spec.pick - 6);
            let selected;
            if (spec.pick === 5) {
                const x3 = Math.max(3, Math.min(spec.pool - 2, Math.round(targetSum / 2)));
                selected = new Set([1, x3 - 1, x3, x3 + 1, spec.pool]);
            } else {
                let diff = Math.max(midNeed + 1, Math.round((spec.pool - 4) * 0.35));
                if ((targetSum - diff) % 2 !== 0) diff += 1;
                const maxFeasibleDiff = Math.min(targetSum - 6, 2 * (spec.pool - 2) - targetSum);
                if (diff > maxFeasibleDiff) {
                    diff = maxFeasibleDiff - ((targetSum - maxFeasibleDiff) % 2);
                }
                const x3 = Math.max(3, Math.floor((targetSum - diff) / 2));
                const xkm2 = Math.min(spec.pool - 2, Math.max(x3 + midNeed + 1, targetSum - x3));
                const x1 = Math.max(1, Math.round(x3 / 3));
                const x2 = Math.max(x1 + 1, Math.min(x3 - 1, Math.round((x1 + x3) / 2)));
                const xkm1 = Math.min(spec.pool - 1, Math.max(xkm2 + 1, Math.round((xkm2 + spec.pool) / 2)));
                const xk = Math.min(spec.pool, Math.max(xkm1 + 1, Math.round((xkm1 + spec.pool) / 2)));
                selected = new Set([x1, x2, x3, xkm2, xkm1, xk]);
                for (let i = 1; i <= midNeed; i++) {
                    const cand = Math.round(x3 + ((xkm2 - x3) * i) / (midNeed + 1));
                    if (cand > x3 && cand < xkm2) selected.add(cand);
                }
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnFlankAsymmetry = document.getElementById('btnFlankAsymmetryBacktest');
    if (btnFlankAsymmetry) {
        btnFlankAsymmetry.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minAsym = 0;
            const maxAsym = Math.max(0, spec.pool - spec.pick);
            let targetAsym = Math.max(
                minAsym,
                Math.min(maxAsym, Math.round((2 * (spec.pool - spec.pick)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/flank-asymmetry/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_flank_asymmetry)) {
                    const rounded = Math.round(Number(res.expected_flank_asymmetry));
                    if (rounded >= minAsym && rounded <= maxAsym) {
                        targetAsym = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minAsym && mid <= maxAsym) {
                        targetAsym = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected flank-asymmetry estimate.
            }

            const budget = Math.max(4, spec.pool - spec.pick + 4);
            const lSpan = Math.max(2, Math.min(Math.floor((budget - targetAsym) / 2), 4));
            const rSpan = Math.max(2, Math.min(budget - lSpan, lSpan + targetAsym));
            const x1 = 1 + Math.max(0, Math.floor((budget - lSpan - rSpan) / 2));
            let selected;
            if (spec.pick === 5) {
                const x3 = Math.min(spec.pool - rSpan, x1 + lSpan);
                const x5 = Math.min(spec.pool, x3 + rSpan);
                const x2 = Math.max(x1 + 1, Math.min(x3 - 1, Math.round((x1 + x3) / 2)));
                const x4 = Math.max(x3 + 1, Math.min(x5 - 1, Math.round((x3 + x5) / 2)));
                selected = new Set([x1, x2, x3, x4, x5]);
            } else {
                const x3 = x1 + lSpan;
                const midNeed = Math.max(0, spec.pick - 6);
                const xkm2 = Math.min(spec.pool - rSpan, Math.max(x3 + midNeed + 1, spec.pool - rSpan - (x1 - 1)));
                const xk = Math.min(spec.pool, xkm2 + rSpan);
                const x2 = Math.max(x1 + 1, Math.min(x3 - 1, x1 + Math.floor(lSpan / 2)));
                const xkm1 = Math.max(xkm2 + 1, Math.min(xk - 1, xkm2 + Math.floor(rSpan / 2)));
                selected = new Set([x1, x2, x3, xkm2, xkm1, xk]);
                for (let i = 1; i <= midNeed; i++) {
                    const cand = Math.round(x3 + ((xkm2 - x3) * i) / (midNeed + 1));
                    if (cand > x3 && cand < xkm2) selected.add(cand);
                }
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).join(', ');
            await runClientTicketBacktest();
        });
    }

    function buildTwoStepFlankTicket(spec, lSpan, rSpan) {
        const x1 = 1 + Math.max(0, Math.floor((spec.pool - spec.pick + 4 - lSpan - rSpan) / 2));
        let selected;
        if (spec.pick === 5) {
            const x3 = Math.min(spec.pool - rSpan, x1 + lSpan);
            const x5 = Math.min(spec.pool, x3 + rSpan);
            const x2 = Math.max(x1 + 1, Math.min(x3 - 1, Math.round((x1 + x3) / 2)));
            const x4 = Math.max(x3 + 1, Math.min(x5 - 1, Math.round((x3 + x5) / 2)));
            selected = new Set([x1, x2, x3, x4, x5]);
        } else {
            const x3 = x1 + lSpan;
            const midNeed = Math.max(0, spec.pick - 6);
            const xkm2 = Math.min(spec.pool - rSpan, Math.max(x3 + midNeed + 1, spec.pool - rSpan - (x1 - 1)));
            const xk = Math.min(spec.pool, xkm2 + rSpan);
            const x2 = Math.max(x1 + 1, Math.min(x3 - 1, x1 + Math.floor(lSpan / 2)));
            const xkm1 = Math.max(xkm2 + 1, Math.min(xk - 1, xkm2 + Math.floor(rSpan / 2)));
            selected = new Set([x1, x2, x3, xkm2, xkm1, xk]);
            for (let i = 1; i <= midNeed; i++) {
                const cand = Math.round(x3 + ((xkm2 - x3) * i) / (midNeed + 1));
                if (cand > x3 && cand < xkm2) selected.add(cand);
            }
        }
        for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
            selected.add(n);
        }
        return [...selected].sort((a, b) => a - b);
    }

    const btnMinFlank = document.getElementById('btnMinFlankBacktest');
    if (btnMinFlank) {
        btnMinFlank.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSpan = 2;
            const maxSpan = Math.max(2, Math.floor((spec.pool - spec.pick + 4) / 2));
            let targetFlank = Math.max(
                minSpan,
                Math.min(maxSpan, Math.round((2 * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/min-flank/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_min_flank)) {
                    const rounded = Math.round(Number(res.expected_min_flank));
                    if (rounded >= minSpan && rounded <= maxSpan) {
                        targetFlank = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minSpan && mid <= maxSpan) {
                        targetFlank = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected min-flank estimate.
            }

            const lSpan = targetFlank;
            const rSpan = Math.min(spec.pool - spec.pick + 4 - lSpan, lSpan + 2);
            input.value = buildTwoStepFlankTicket(spec, lSpan, rSpan).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMaxFlank = document.getElementById('btnMaxFlankBacktest');
    if (btnMaxFlank) {
        btnMaxFlank.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSpan = 2;
            const maxSpan = Math.max(2, spec.pool - spec.pick + 2);
            let targetFlank = Math.max(
                minSpan,
                Math.min(maxSpan, Math.round((3 * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/max-flank/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_max_flank)) {
                    const rounded = Math.round(Number(res.expected_max_flank));
                    if (rounded >= minSpan && rounded <= maxSpan) {
                        targetFlank = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minSpan && mid <= maxSpan) {
                        targetFlank = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected max-flank estimate.
            }

            const lSpan = targetFlank;
            const rSpan = Math.max(
                minSpan,
                Math.min(lSpan, spec.pool - spec.pick + 4 - lSpan, Math.max(minSpan, Math.round(lSpan * 0.65))),
            );
            input.value = buildTwoStepFlankTicket(spec, lSpan, rSpan).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnFlankSum = document.getElementById('btnFlankSumBacktest');
    if (btnFlankSum) {
        btnFlankSum.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minSum = 4;
            const maxSum = Math.max(4, spec.pool - spec.pick + 4);
            let targetSum = Math.max(
                minSum,
                Math.min(maxSum, Math.round((4 * (spec.pool + 1)) / (spec.pick + 1))),
            );
            try {
                const res = await fetchJSON(`/api/flank-sum/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_flank_sum)) {
                    const rounded = Math.round(Number(res.expected_flank_sum));
                    if (rounded >= minSum && rounded <= maxSum) {
                        targetSum = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minSum && mid <= maxSum) {
                        targetSum = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected flank-sum estimate.
            }

            const lSpan = Math.max(2, Math.floor(targetSum / 2));
            const rSpan = Math.max(2, targetSum - lSpan);
            input.value = buildTwoStepFlankTicket(spec, lSpan, rSpan).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnGapContrast = document.getElementById('btnGapContrastBacktest');
    if (btnGapContrast) {
        btnGapContrast.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minC = -Math.max(0, spec.pool - spec.pick);
            const maxC = Math.max(0, spec.pool - spec.pick);
            let targetContrast = 0;
            try {
                const res = await fetchJSON(`/api/gap-contrast/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_gap_contrast)) {
                    const rounded = Math.round(Number(res.expected_gap_contrast));
                    if (rounded >= minC && rounded <= maxC) {
                        targetContrast = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minC && mid <= maxC) {
                        targetContrast = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses expected zero-mean gap contrast.
            }

            const budget = Math.max(4, spec.pool - spec.pick + 4);
            const baseB = Math.max(2, Math.min(budget - 2, Math.floor((budget - Math.abs(targetContrast)) / 2)));
            const targetA = Math.max(2, Math.min(budget - baseB, baseB + targetContrast));
            const targetB = Math.max(2, Math.min(budget - targetA, targetA - targetContrast));
            const g1 = Math.max(1, Math.floor(targetA / 2));
            const g4 = Math.max(1, targetA - g1);
            const g2 = Math.max(1, Math.floor(targetB / 2));
            const g3 = Math.max(1, targetB - g2);
            const x1 = 1 + Math.max(0, Math.floor((budget - targetA - targetB) / 2));
            const x2 = x1 + g1;
            const x3 = x2 + g2;
            const xk = Math.min(spec.pool, spec.pool - Math.max(0, x1 - 1));
            const xkm1 = xk - g4;
            const xkm2 = xkm1 - g3;
            const selected = new Set([x1, x2, x3]);
            if (spec.pick === 5) {
                selected.add(Math.min(spec.pool - 1, Math.max(x3 + 1, xkm1)));
                selected.add(xk);
            } else {
                selected.add(xkm2);
                selected.add(xkm1);
                selected.add(xk);
                const midNeed = Math.max(0, spec.pick - 6);
                for (let i = 1; i <= midNeed; i++) {
                    const cand = Math.round(x3 + ((xkm2 - x3) * i) / (midNeed + 1));
                    if (cand > x3 && cand < xkm2) selected.add(cand);
                }
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).slice(0, spec.pick).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnEdgeGapContrast = document.getElementById('btnEdgeGapContrastBacktest');
    if (btnEdgeGapContrast) {
        btnEdgeGapContrast.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minE = -Math.max(0, spec.pool - spec.pick + 2);
            const maxE = spec.pool - spec.pick - 2;
            let targetE = -2;
            try {
                const res = await fetchJSON(`/api/edge-gap-contrast/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_edge_gap_contrast)) {
                    const rounded = Math.round(Number(res.expected_edge_gap_contrast));
                    if (rounded >= minE && rounded <= maxE) {
                        targetE = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minE && mid <= maxE) {
                        targetE = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact universal expectation -2.
            }

            const budget = Math.max(2, spec.pool - spec.pick + 2);
            const targetA = Math.max(2, Math.min(budget, Math.floor((budget - targetE) / 2)));
            const targetM = Math.max(0, Math.min(budget - targetA, targetA + targetE));
            const m1 = Math.floor(targetM / 2);
            const m2 = targetM - m1;
            const a1 = Math.max(1, Math.floor(targetA / 2));
            const a2 = Math.max(1, targetA - a1);
            const x1 = 1 + m1;
            const x2 = x1 + a1;
            const xk = spec.pool - m2;
            const xkm1 = xk - a2;
            const selected = new Set([x1, x2, xkm1, xk]);
            const midNeed = Math.max(0, spec.pick - 4);
            for (let i = 1; i <= midNeed; i++) {
                const cand = Math.round(x2 + ((xkm1 - x2) * i) / (midNeed + 1));
                if (cand > x2 && cand < xkm1) selected.add(cand);
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).slice(0, spec.pick).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMarginShoulderContrast = document.getElementById('btnMarginShoulderContrastBacktest');
    if (btnMarginShoulderContrast) {
        btnMarginShoulderContrast.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minD = -Math.max(0, spec.pool - spec.pick + 2);
            const maxD = spec.pool - spec.pick - 2;
            let targetD = -2;
            try {
                const res = await fetchJSON(`/api/margin-shoulder-contrast/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_margin_shoulder_contrast)) {
                    const rounded = Math.round(Number(res.expected_margin_shoulder_contrast));
                    if (rounded >= minD && rounded <= maxD) {
                        targetD = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minD && mid <= maxD) {
                        targetD = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact universal expectation -2.
            }

            const budget = Math.max(2, spec.pool - spec.pick + 2);
            const targetB = Math.max(2, Math.min(budget, Math.floor((budget - targetD) / 2)));
            const targetM = Math.max(0, Math.min(budget - targetB, targetB + targetD));
            const m1 = Math.floor(targetM / 2);
            const m2 = targetM - m1;
            const b1 = Math.max(1, Math.floor(targetB / 2));
            const b2 = Math.max(1, targetB - b1);
            const x1 = 1 + m1;
            const xk = spec.pool - m2;
            const selected = new Set([x1, xk]);
            if (spec.pick === 5) {
                const span2to4 = xk - x1 - 2;
                const extra = Math.max(0, span2to4 - (b1 + b2));
                const o1 = 1 + Math.floor(extra / 2);
                const x2 = x1 + o1;
                const x3 = x2 + b1;
                const x4 = x3 + b2;
                selected.add(x2);
                selected.add(x3);
                selected.add(x4);
            } else {
                const x2 = x1 + 1;
                const x3 = x2 + b1;
                const xkm1 = xk - 1;
                const xkm2 = xkm1 - b2;
                selected.add(x2);
                selected.add(x3);
                selected.add(xkm2);
                selected.add(xkm1);
                const midNeed = Math.max(0, spec.pick - 6);
                for (let i = 1; i <= midNeed; i++) {
                    const cand = Math.round(x3 + ((xkm2 - x3) * i) / (midNeed + 1));
                    if (cand > x3 && cand < xkm2) selected.add(cand);
                }
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).slice(0, spec.pick).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnMarginShoulderSum = document.getElementById('btnMarginShoulderSumBacktest');
    if (btnMarginShoulderSum) {
        btnMarginShoulderSum.addEventListener('click', async () => {
            const game = gameSel.value;
            const spec = BACKTEST_SPECS[game] || BACKTEST_SPECS.power655;
            const minS = 2;
            const maxS = Math.max(2, spec.pool - spec.pick + 2);
            let targetS = Math.max(minS, Math.min(maxS, Math.round(2 + (4 * (spec.pool - spec.pick)) / (spec.pick + 1))));
            try {
                const res = await fetchJSON(`/api/margin-shoulder-sum/${encodeURIComponent(game)}?limit=500`);
                if (spec.pick === spec.drawn && Number.isFinite(res?.expected_margin_shoulder_sum)) {
                    const rounded = Math.round(Number(res.expected_margin_shoulder_sum));
                    if (rounded >= minS && rounded <= maxS) {
                        targetS = rounded;
                    }
                } else if (
                    spec.pick === spec.drawn &&
                    Array.isArray(res?.balanced_band) &&
                    res.balanced_band.length === 2
                ) {
                    const mid = Math.round((Number(res.balanced_band[0]) + Number(res.balanced_band[1])) / 2);
                    if (Number.isInteger(mid) && mid >= minS && mid <= maxS) {
                        targetS = mid;
                    }
                }
            } catch (_) {
                // Static deployment fallback uses exact expectation 2 + 4*(N-k)/(k+1).
            }

            const targetM = Math.max(0, Math.floor((targetS - 2) / 2));
            const targetB = Math.max(2, targetS - targetM);
            const m1 = Math.floor(targetM / 2);
            const m2 = targetM - m1;
            const b1 = Math.max(1, Math.floor(targetB / 2));
            const b2 = Math.max(1, targetB - b1);
            const x1 = 1 + m1;
            const xk = spec.pool - m2;
            const selected = new Set([x1, xk]);
            if (spec.pick === 5) {
                const span2to4 = xk - x1 - 2;
                const extra = Math.max(0, span2to4 - (b1 + b2));
                const o1 = 1 + Math.floor(extra / 2);
                const x2 = x1 + o1;
                const x3 = x2 + b1;
                const x4 = x3 + b2;
                selected.add(x2);
                selected.add(x3);
                selected.add(x4);
            } else {
                const x2 = x1 + 1;
                const x3 = x2 + b1;
                const xkm1 = xk - 1;
                const xkm2 = xkm1 - b2;
                selected.add(x2);
                selected.add(x3);
                selected.add(xkm2);
                selected.add(xkm1);
                const midNeed = Math.max(0, spec.pick - 6);
                for (let i = 1; i <= midNeed; i++) {
                    const cand = Math.round(x3 + ((xkm2 - x3) * i) / (midNeed + 1));
                    if (cand > x3 && cand < xkm2) selected.add(cand);
                }
            }
            for (let n = 1; n <= spec.pool && selected.size < spec.pick; n++) {
                selected.add(n);
            }
            input.value = [...selected].sort((a, b) => a - b).slice(0, spec.pick).join(', ');
            await runClientTicketBacktest();
        });
    }

    const btnEdgeShoulderAsymmetry = document.getElementById('btnEdgeShoulderAsymmetryBacktest');
    if (btnEdgeShoulderAsymmetry) {
        btnEdgeShoulderAsymmetry.addEventListener('click', async () => {
            const game = document.getElementById('gameSelect')?.value || 'mega645';
            btnEdgeShoulderAsymmetry.disabled = true;
            try {
                const res = await fetchJSON(`/api/edge-shoulder-asymmetry/${encodeURIComponent(game)}?limit=500`);
                const rows = (res.distribution || []).slice(0, 14).map((r) => (
                    `<tr><td><code>${r.asymmetry >= 0 ? '+' : ''}${r.asymmetry}</code></td><td>${r.draws}</td><td>${r.observed_pct}%</td><td>${r.theoretical_pct}%</td><td>${r.delta_pct >= 0 ? '+' : ''}${r.delta_pct}%</td></tr>`
                )).join('');
                const box = document.getElementById('insightsDynamicOutput') || document.getElementById('backtestResultBox');
                if (box) {
                    box.innerHTML = `
                        <div class="stat-summary">
                            <strong>Độ lệch lề-khe kề chuẩn ((a<sub>2</sub>-2) - (N-a<sub>k-1</sub>-1)) — ${game}</strong>
                            <div>Kỳ gần nhất: <code>${res.latest_asymmetry >= 0 ? '+' : ''}${res.latest_asymmetry}</code> (Trái: ${res.latest_left_edge_shoulder}, Phải: ${res.latest_right_edge_shoulder}) | Trung bình: <code>${res.mean_asymmetry}</code> (Lý thuyết: <code>${res.expected_asymmetry}</code>)</div>
                            <div>Lệch trái (&gt;0): <code>${res.left_heavy_pct}%</code> | Lệch phải (&lt;0): <code>${res.right_heavy_pct}%</code> | Cân bằng (|D|&le;3): <code>${res.balanced_rate_pct}%</code> (LT: ${res.expected_balanced_rate_pct}%) | z=${res.z_score}</div>
                        </div>
                        <table class="data-table"><thead><tr><th>Độ lệch D</th><th>Số kỳ</th><th>Thực tế</th><th>Lý thuyết</th><th>Chênh</th></tr></thead><tbody>${rows}</tbody></table>
                    `;
                }
            } catch (err) {
                console.error('Edge-shoulder asymmetry error:', err);
            } finally {
                btnEdgeShoulderAsymmetry.disabled = false;
            }
        });
    }

    const btnEdgeShoulderSum = document.getElementById('btnEdgeShoulderSumBacktest');
    if (btnEdgeShoulderSum) {
        btnEdgeShoulderSum.addEventListener('click', async () => {
            const game = document.getElementById('gameSelect')?.value || 'mega645';
            btnEdgeShoulderSum.disabled = true;
            try {
                const res = await fetchJSON(`/api/edge-shoulder-sum/${encodeURIComponent(game)}?limit=500`);
                const rows = (res.distribution || []).slice(0, 14).map((r) => (
                    `<tr><td><code>${r.edge_shoulder_sum}</code></td><td>${r.draws}</td><td>${r.observed_pct}%</td><td>${r.theoretical_pct}%</td><td>${r.delta_pct >= 0 ? '+' : ''}${r.delta_pct}%</td></tr>`
                )).join('');
                const box = document.getElementById('insightsDynamicOutput') || document.getElementById('backtestResultBox');
                if (box) {
                    box.innerHTML = `
                        <div class="stat-summary">
                            <strong>Tổng khoảng lề-khe ngoài chuẩn ((a<sub>2</sub>-2) + (N-a<sub>k-1</sub>-1)) — ${game}</strong>
                            <div>Kỳ gần nhất: <code>${res.latest_edge_shoulder_sum}</code> (Trái: ${res.latest_left_edge_shoulder}, Phải: ${res.latest_right_edge_shoulder}) | Trung bình: <code>${res.mean_edge_shoulder_sum}</code> (Lý thuyết: <code>${res.expected_edge_shoulder_sum}</code>)</div>
                            <div>Vùng cân bằng [${res.balanced_band[0]}..${res.balanced_band[1]}]: <code>${res.balanced_rate_pct}%</code> (LT: ${res.expected_balanced_rate_pct}%) | z=${res.z_score}</div>
                        </div>
                        <table class="data-table"><thead><tr><th>Tổng S</th><th>Số kỳ</th><th>Thực tế</th><th>Lý thuyết</th><th>Chênh</th></tr></thead><tbody>${rows}</tbody></table>
                    `;
                }
            } catch (err) {
                console.error('Edge-shoulder sum error:', err);
            } finally {
                btnEdgeShoulderSum.disabled = false;
            }
        });
    }

    const btnMinEdgeShoulder = document.getElementById('btnMinEdgeShoulderBacktest');
    if (btnMinEdgeShoulder) {
        btnMinEdgeShoulder.addEventListener('click', async () => {
            const game = document.getElementById('gameSelect')?.value || 'mega645';
            btnMinEdgeShoulder.disabled = true;
            try {
                const res = await fetchJSON(`/api/min-edge-shoulder/${encodeURIComponent(game)}?limit=500`);
                const rows = (res.distribution || []).slice(0, 14).map((r) => (
                    `<tr><td><code>${r.min_edge_shoulder}</code></td><td>${r.draws}</td><td>${r.observed_pct}%</td><td>${r.theoretical_pct}%</td><td>${r.delta_pct >= 0 ? '+' : ''}${r.delta_pct}%</td></tr>`
                )).join('');
                const box = document.getElementById('insightsDynamicOutput') || document.getElementById('backtestResultBox');
                if (box) {
                    box.innerHTML = `
                        <div class="stat-summary">
                            <strong>Lề-khe ngoài tối thiểu chuẩn (min(a<sub>2</sub>-2, N-a<sub>k-1</sub>-1)) — ${game}</strong>
                            <div>Kỳ gần nhất: <code>${res.latest_min_edge_shoulder}</code> (Trái: ${res.latest_left_edge_shoulder}, Phải: ${res.latest_right_edge_shoulder}) | Trung bình: <code>${res.mean_min_edge_shoulder}</code> (Lý thuyết: <code>${res.expected_min_edge_shoulder}</code>)</div>
                            <div>Vùng hẹp [${res.tight_band[0]}..${res.tight_band[1]}]: <code>${res.tight_rate_pct}%</code> (LT: ${res.expected_tight_rate_pct}%) | z=${res.z_score}</div>
                        </div>
                        <table class="data-table"><thead><tr><th>Min M</th><th>Số kỳ</th><th>Thực tế</th><th>Lý thuyết</th><th>Chênh</th></tr></thead><tbody>${rows}</tbody></table>
                    `;
                }
            } catch (err) {
                console.error('Min edge-shoulder error:', err);
            } finally {
                btnMinEdgeShoulder.disabled = false;
            }
        });
    }

    const btnMaxEdgeShoulder = document.getElementById('btnMaxEdgeShoulderBacktest');
    if (btnMaxEdgeShoulder) {
        btnMaxEdgeShoulder.addEventListener('click', async () => {
            const game = document.getElementById('gameSelect')?.value || 'mega645';
            btnMaxEdgeShoulder.disabled = true;
            try {
                const res = await fetchJSON(`/api/max-edge-shoulder/${encodeURIComponent(game)}?limit=500`);
                const rows = (res.distribution || []).slice(0, 14).map((r) => (
                    `<tr><td><code>${r.max_edge_shoulder}</code></td><td>${r.draws}</td><td>${r.observed_pct}%</td><td>${r.theoretical_pct}%</td><td>${r.delta_pct >= 0 ? '+' : ''}${r.delta_pct}%</td></tr>`
                )).join('');
                const box = document.getElementById('insightsDynamicOutput') || document.getElementById('backtestResultBox');
                if (box) {
                    box.innerHTML = `
                        <div class="stat-summary">
                            <strong>Lề-khe ngoài cực đại chuẩn (max(a<sub>2</sub>-2, N-a<sub>k-1</sub>-1)) — ${game}</strong>
                            <div>Kỳ gần nhất: <code>${res.latest_max_edge_shoulder}</code> (Trái: ${res.latest_left_edge_shoulder}, Phải: ${res.latest_right_edge_shoulder}) | Trung bình: <code>${res.mean_max_edge_shoulder}</code> (Lý thuyết: <code>${res.expected_max_edge_shoulder}</code>)</div>
                            <div>Vùng rộng [${res.wide_band[0]}..${res.wide_band[1]}]: <code>${res.wide_rate_pct}%</code> (LT: ${res.expected_wide_rate_pct}%) | z=${res.z_score}</div>
                        </div>
                        <table class="data-table"><thead><tr><th>Max M</th><th>Số kỳ</th><th>Thực tế</th><th>Lý thuyết</th><th>Chênh</th></tr></thead><tbody>${rows}</tbody></table>
                    `;
                }
            } catch (err) {
                console.error('Max edge-shoulder error:', err);
            } finally {
                btnMaxEdgeShoulder.disabled = false;
            }
        });
    }

    const btnEdgeShoulderAbsAsymmetry = document.getElementById('btnEdgeShoulderAbsAsymmetryBacktest');
    if (btnEdgeShoulderAbsAsymmetry) {
        btnEdgeShoulderAbsAsymmetry.addEventListener('click', async () => {
            const game = document.getElementById('gameSelect')?.value || 'mega645';
            btnEdgeShoulderAbsAsymmetry.disabled = true;
            try {
                const res = await fetchJSON(`/api/edge-shoulder-abs-asymmetry/${encodeURIComponent(game)}?limit=500`);
                const rows = (res.distribution || []).slice(0, 14).map((r) => (
                    `<tr><td><code>${r.edge_shoulder_abs_asymmetry}</code></td><td>${r.draws}</td><td>${r.observed_pct}%</td><td>${r.theoretical_pct}%</td><td>${r.delta_pct >= 0 ? '+' : ''}${r.delta_pct}%</td></tr>`
                )).join('');
                const box = document.getElementById('insightsDynamicOutput') || document.getElementById('backtestResultBox');
                if (box) {
                    box.innerHTML = `
                        <div class="stat-summary">
                            <strong>Độ lệch tuyệt đối lề-khe ngoài (|(a<sub>2</sub>-2) - (N-a<sub>k-1</sub>-1)|) — ${game}</strong>
                            <div>Kỳ gần nhất: <code>${res.latest_edge_shoulder_abs_asymmetry}</code> (Trái: ${res.latest_left_edge_shoulder}, Phải: ${res.latest_right_edge_shoulder}) | Trung bình: <code>${res.mean_edge_shoulder_abs_asymmetry}</code> (Lý thuyết: <code>${res.expected_edge_shoulder_abs_asymmetry}</code>)</div>
                            <div>Vùng cân bằng [${res.balanced_band[0]}..${res.balanced_band[1]}]: <code>${res.balanced_rate_pct}%</code> (LT: ${res.expected_balanced_rate_pct}%) | z=${res.z_score}</div>
                        </div>
                        <table class="data-table"><thead><tr><th>Độ lệch |D|</th><th>Số kỳ</th><th>Thực tế</th><th>Lý thuyết</th><th>Chênh</th></tr></thead><tbody>${rows}</tbody></table>
                    `;
                }
            } catch (err) {
                console.error('Edge-shoulder abs asymmetry error:', err);
            } finally {
                btnEdgeShoulderAbsAsymmetry.disabled = false;
            }
        });
    }

    if (btnProfile) {
        btnProfile.addEventListener('click', () => runClientTicketProfile());
    }

    btnRun.addEventListener('click', () => runClientTicketBacktest());
}

async function runClientTicketProfile() {
    const out = document.getElementById('btProfileOut');
    const gameSel = document.getElementById('btGameSelect');
    const input = document.getElementById('btNumbersInput');
    if (!out || !gameSel || !input) return;

    const parsedRes = parseBacktestTicketInput(gameSel.value, input.value);
    if (parsedRes.error) {
        out.innerHTML = `<span style="color:#ef4444">${esc(parsedRes.error)}</span>`;
        return;
    }
    const { spec, ticket } = parsedRes;
    const localProfile = computeClientTicketProfile(spec.pool, spec.pick, ticket);
    renderTicketProfileCard(out, localProfile);

    try {
        const apiProfile = await fetchJSON(
            `/api/ticket-profile/${encodeURIComponent(gameSel.value)}?numbers=${encodeURIComponent(ticket.join(','))}`,
        );
        if (apiProfile && typeof apiProfile.crowding_risk === 'string') {
            renderTicketProfileCard(out, apiProfile);
        }
    } catch (_) {
        // Static deployment fallback already rendered localProfile above.
    }
}

function renderTicketBacktestTable(out, payload) {
    const {
        ticket, nDraws, totalSpent, totalWon, profit, roi,
        bestMatch, wins, meanMatch, expectedMean, zScore, pValue, dist,
    } = payload;
    const breakdown = Object.keys(dist || {})
        .map(Number)
        .sort((a, b) => b - a)
        .map(k => `${k} số: ${dist[k]} kỳ`)
        .join(' · ');

    out.innerHTML = `<div class="history-table"><table><thead><tr>
        <th>Bộ số</th><th>Số kỳ kiểm chứng</th><th>Tổng chi</th><th>Tổng thưởng</th><th>ROI</th><th>Cao nhất</th><th>TB trúng vs may rủi</th>
    </tr></thead><tbody><tr>
        <td style="font-family:'JetBrains Mono',monospace">${esc(ticket.join(' - '))}</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(nDraws.toLocaleString('vi-VN'))}</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(formatBigVND(totalSpent))}</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(formatBigVND(totalWon))}</td>
        <td style="font-family:'JetBrains Mono',monospace;color:${profit >= 0 ? '#10b981' : '#ef4444'}">${esc(roi)}%</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(bestMatch)} (${esc(((wins / nDraws) * 100).toFixed(1))}% kỳ có thưởng)</td>
        <td style="font-family:'JetBrains Mono',monospace">${esc(meanMatch.toFixed(3))} vs ${esc(expectedMean.toFixed(3))} (z=${esc(zScore.toFixed(2))}, p=${esc(pValue.toFixed(3))})</td>
    </tr></tbody></table></div>
    <p style="margin-top:8px;color:var(--text-muted)">Phân bố số trùng: ${esc(breakdown)}</p>`;
}

async function runClientTicketBacktest() {
    const out = document.getElementById('btResult');
    const profileOut = document.getElementById('btProfileOut');
    const gameSel = document.getElementById('btGameSelect');
    const input = document.getElementById('btNumbersInput');
    if (!out || !gameSel || !input) return;

    const game = gameSel.value;
    const parsedRes = parseBacktestTicketInput(game, input.value);
    if (parsedRes.error) {
        out.innerHTML = `<span style="color:#ef4444">${esc(parsedRes.error)}</span>`;
        return;
    }
    const { spec, ticket } = parsedRes;
    if (profileOut) {
        renderTicketProfileCard(profileOut, computeClientTicketProfile(spec.pool, spec.pick, ticket));
    }

    out.innerHTML = '<div class="loading"><i class="fas fa-spinner fa-spin"></i> Đang chấm trên dữ liệu lịch sử...</div>';
    const history = await fetchJSON(`${DATA_BASE}/${game}_history.json`);
    const draws = (Array.isArray(history) ? history : history?.draws || [])
        .map(r => (Array.isArray(r?.numbers) ? r.numbers.slice(0, spec.drawn) : []))
        .filter(d => d.length >= spec.drawn);

    if (!draws.length) {
        const apiRes = await fetchJSON(`/api/check-ticket/${encodeURIComponent(game)}?numbers=${encodeURIComponent(ticket.join(','))}`);
        if (!apiRes || !apiRes.draws_checked) {
            out.innerHTML = '<span style="color:#ef4444">Chưa có dữ liệu lịch sử để kiểm chứng.</span>';
            return;
        }
        const st = apiRes.skill_test || {};
        renderTicketBacktestTable(out, {
            ticket,
            nDraws: apiRes.draws_checked,
            totalSpent: apiRes.total_cost_vnd,
            totalWon: apiRes.total_prize_vnd,
            profit: apiRes.net_profit_vnd,
            roi: Number(apiRes.roi_pct || 0).toFixed(1),
            bestMatch: apiRes.best_match ?? 0,
            wins: apiRes.winning_draws_count ?? 0,
            meanMatch: Number(st.mean_matches ?? 0),
            expectedMean: Number(st.expected_matches ?? 0),
            zScore: Number(st.z ?? 0),
            pValue: Number(st.p_value ?? 1),
            dist: apiRes.match_distribution || {},
        });
        return;
    }

    const ticketSet = new Set(ticket);
    const prizes = PRIZE_TABLE[game] || {};
    const dist = {};
    let totalMatches = 0;
    let totalWon = 0;
    let wins = 0;
    let bestMatch = 0;

    for (const d of draws) {
        let m = 0;
        for (const n of d) {
            if (ticketSet.has(n)) m++;
        }
        dist[m] = (dist[m] || 0) + 1;
        totalMatches += m;
        if (m > bestMatch) bestMatch = m;
        const prize = prizes[m] || 0;
        totalWon += prize;
        if (prize > 0) wins++;
    }

    const nDraws = draws.length;
    const totalSpent = nDraws * 10000;
    const profit = totalWon - totalSpent;
    const roi = ((profit / totalSpent) * 100).toFixed(1);
    const meanMatch = totalMatches / nDraws;
    const p = spec.drawn / spec.pool;
    const expectedMean = spec.pick * p;
    const variance = spec.pick * p * (1 - p) * (spec.pool - spec.pick) / (spec.pool - 1);
    const zScore = (meanMatch - expectedMean) / Math.sqrt(variance / nDraws);
    const pValue = erfcApprox(Math.abs(zScore) / Math.SQRT2);

    renderTicketBacktestTable(out, {
        ticket,
        nDraws,
        totalSpent,
        totalWon,
        profit,
        roi,
        bestMatch,
        wins,
        meanMatch,
        expectedMean,
        zScore,
        pValue,
        dist,
    });
}
