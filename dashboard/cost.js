(() => {
  "use strict";

  const OFFSET_HINT = /回款|冲抵|退款|返还|退回|返款|抵扣|抵账|补偿|\bcredit note\b|\brefund\b|\boffset\b/i;
  const GIFT_HINT = /获赠|赠送|赠额|赠品|赠予|赠与|白送|gift/i;
  const LEADING_CNY = /^\s*([+-]?)\s*(?:(?:¥|￥)\s*([\d,]+(?:\.\d+)?)\s*(?:元)?|([\d,]+(?:\.\d+)?)\s*(?:元|人民币|CNY|RMB))/i;
  const EXPLICIT_CNY = /(?:实扣|实付|实际支付|人民币支付)\s*[:：]?\s*([+-]?)\s*(?:(?:¥|￥)\s*([\d,]+(?:\.\d+)?)\s*(?:元)?|([\d,]+(?:\.\d+)?)\s*(?:元|人民币|CNY|RMB))/i;

  function validMonthDate(value) {
    const match = String(value || "").trim().match(/^(\d{4})-(\d{2})-(\d{2})(?:\b|$)/);
    if (!match) return "";
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    const date = new Date(Date.UTC(year, month - 1, day));
    if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return "";
    return `${match[1]}-${match[2]}`;
  }

  function parseCnyAmount(raw, item = "") {
    const source = String(raw || "").trim();
    let match = source.match(LEADING_CNY);
    let explicit = false;
    if (!match) {
      match = source.match(EXPLICIT_CNY);
      explicit = Boolean(match);
    }
    if (!match) return { kind: "unknown", amount: null, note: source };

    const digits = match[2] || match[3];
    if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?$/.test(digits)) {
      return { kind:"unknown", amount:null, note:source };
    }
    const sign = match[1] === "-" ? -1 : 1;
    const numeric = Number(digits.replace(/,/g, ""));
    if (!Number.isFinite(numeric) || numeric < 0) return { kind: "unknown", amount: null, note: source };
    const cents = Math.round(numeric * 100);
    const value = cents / 100;
    const remainder = source.slice(match.index + match[0].length).trim().replace(/^[·,，;；:：\s]+/, "");
    const note = explicit ? source : remainder;

    if (/^(?:USD|JPY|TRY|EUR|美元|日元|欧元)/i.test(remainder) || !Number.isSafeInteger(cents)) {
      return { kind:"unknown", amount:null, note:source };
    }
    if (sign < 0) return { kind: "offset", amount: value, note };
    if (value === 0 && GIFT_HINT.test(`${source} ${item}`)) return { kind: "gift", amount: 0, note };
    if (value > 0 && GIFT_HINT.test(source) && !explicit) return {kind:"unknown", amount:null, note:source};
    if (value === 0) return { kind: "zero", amount: 0, note };
    if (OFFSET_HINT.test(`${source} ${item}`)) return { kind: "offset", amount: value, note };
    return { kind: "debit", amount: value, note };
  }

  function parseLedgerRows(rows) {
    return Array.from(rows || []).map((row) => {
      const date = String(row.date || "").trim();
      const month = validMonthDate(date);
      const item = String(row.item || "").trim();
      const rawAmount = String(row.amount || "").trim();
      const parsed = parseCnyAmount(rawAmount, item);
      return { date, month, item, rawAmount, ...parsed };
    }).filter((row) => row.month);
  }

  function availableMonths(entries) {
    return [...new Set(Array.from(entries || [], (entry) => entry.month).filter(Boolean))].sort().reverse();
  }

  function summarizeMonth(entries, month) {
    const rows = Array.from(entries || []).filter((entry) => entry.month === month);
    let debitsCents = 0;
    let offsetsCents = 0;
    let unknownCount = 0;
    let giftCount = 0;
    let zeroCount = 0;
    for (const row of rows) {
      const cents = Math.round((row.amount || 0) * 100);
      if (row.kind === "debit") debitsCents += cents;
      else if (row.kind === "offset") offsetsCents += cents;
      else if (row.kind === "unknown") unknownCount += 1;
      else if (row.kind === "gift") giftCount += 1;
      else if (row.kind === "zero") zeroCount += 1;
    }
    return {
      month,
      count: rows.length,
      debits: debitsCents / 100,
      offsets: offsetsCents / 100,
      net: (debitsCents - offsetsCents) / 100,
      unknownCount,
      giftCount,
      zeroCount,
      rows,
    };
  }

  function comparePrevious(entries, summary) {
    if (!summary.month || !summary.count || summary.unknownCount) return null;
    const [year, month] = summary.month.split("-").map(Number);
    const prior = new Date(Date.UTC(year,month-2,1)).toISOString().slice(0,7);
    const previous = summarizeMonth(entries, prior);
    if (!previous.count || previous.unknownCount) return null;
    return {month:prior, net:previous.net, diff:Math.round((summary.net - previous.net)*100)/100};
  }

  function textNode(doc, tag, className, text) {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }

  function money(value) {
    return `${Number(value || 0).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} 元`;
  }

  function readLedgerTable(table) {
    return Array.from(table.querySelectorAll("tbody tr"), (tr) => {
      const cells = Array.from(tr.querySelectorAll("td"));
      const read = (selector, fallback) => {
        const cell = tr.querySelector(selector) || cells[fallback];
        return cell ? cell.textContent.trim().replace(/\s+/g, " ") : "";
      };
      return { date: read(".ldate", 0), item: read(".litem", 1), amount: read(".amt", 2) };
    });
  }

  function mount(doc) {
    const summaryStrip = doc.querySelector(".summary-strip.subs-kpi");
    const ledgerTable = doc.querySelector("table.ledger");
    if (!summaryStrip || !ledgerTable || doc.getElementById("costViewPanel")) return false;

    // querySelectorAll includes collapsed rows: their `hidden` state is presentation only.
    const entries = parseLedgerRows(readLedgerTable(ledgerTable));
    const months = availableMonths(entries);
    const panel = textNode(doc, "section", "cost-view");
    panel.id = "costViewPanel";
    panel.setAttribute("aria-label", "按月消费明细");

    const head = textNode(doc, "div", "cost-view__head");
    const titleBlock = textNode(doc, "div", "cost-view__title-block");
    titleBlock.append(textNode(doc, "h2", "cost-view__title", "月度实付与冲抵"));
    titleBlock.append(textNode(doc, "p", "cost-view__hint", "只汇总台账中已标明的人民币金额，未计入的记录单独列出。"));
    head.append(titleBlock);
    const pickerLabel = textNode(doc, "label", "cost-view__picker-label", "月份");
    const picker = textNode(doc, "select", "cost-view__picker");
    picker.id = "costViewMonth";
    picker.setAttribute("aria-label", "选择消费月份");
    if (months.length) {
      for (const month of months) {
        const option = textNode(doc, "option", "", month);
        option.value = month;
        picker.append(option);
      }
      picker.value = months[0];
    } else {
      const option = textNode(doc, "option", "", "暂无可选月份");
      option.value = "";
      picker.append(option);
      picker.disabled = true;
    }
    pickerLabel.append(picker);
    head.append(pickerLabel);
    panel.append(head);

    const cards = textNode(doc, "div", "cost-view__totals");
    const details = textNode(doc, "div", "cost-view__details");
    const change = textNode(doc, "p", "cost-view__change");
    change.setAttribute("role", "status");
    panel.append(cards, change, details);
    summaryStrip.insertAdjacentElement("afterend", panel);

    function render() {
      const summary = summarizeMonth(entries, picker.value);
      cards.replaceChildren();
      const showAmount = summary.count > summary.unknownCount ? money : () => "—";
      const totalCards = [
        ["实际支出", showAmount(summary.debits), "debit"],
        ["冲抵 / 回款", showAmount(summary.offsets), "offset"],
        ["净支出", showAmount(summary.net), "net"],
        ["未计入", `${summary.unknownCount} 笔`, "unknown"],
      ];
      for (const [label, value, kind] of totalCards) {
        const card = textNode(doc, "div", `cost-view__total cost-view__total--${kind}`);
        card.append(textNode(doc, "span", "cost-view__total-label", label));
        card.append(textNode(doc, "strong", "cost-view__total-value", value));
        cards.append(card);
      }

      const previous = comparePrevious(entries, summary);
      if (previous) {
        const delta = previous.diff === 0 ? "持平" :
          (previous.diff > 0 ? "多支出 " : "少支出 ") + money(Math.abs(previous.diff));
        change.textContent = previous.month + " 台账净支出 " + money(previous.net) + "，所选月" + delta + "。仅比较已记账金额。";
      } else {
        change.textContent = summary.unknownCount
          ? "存在无法确认的金额，合计仅含可识别的人民币记录。"
          : "缺少可比的上月台账，未计算差额。";
      }
      details.replaceChildren();
      const detailHead = textNode(doc, "div", "cost-view__detail-head");
      detailHead.append(textNode(doc, "h3", "cost-view__detail-title", `${picker.value || "本月"} 台账明细`));
      detailHead.append(textNode(doc, "span", "cost-view__row-count", `${summary.count} 笔 · 零元赠额 ${summary.giftCount} 笔`));
      details.append(detailHead);

      if (!summary.rows.length) {
        details.append(textNode(doc, "p", "cost-view__empty", "这个月没有可汇总的有日期台账记录。"));
        return;
      }
      const wrap = textNode(doc, "div", "cost-view__table-wrap");
      const table = textNode(doc, "table", "cost-view__table");
      const thead = doc.createElement("thead");
      const header = doc.createElement("tr");
      for (const name of ["日期", "项目", "金额 / 说明"]) header.append(textNode(doc, "th", "", name));
      thead.append(header);
      const tbody = doc.createElement("tbody");
      for (const row of summary.rows) {
        const tr = doc.createElement("tr");
        tr.append(textNode(doc, "td", "cost-view__date", row.date));
        tr.append(textNode(doc, "td", "cost-view__item", row.item || "未注明项目"));
        const amountCell = textNode(doc, "td", `cost-view__amount cost-view__amount--${row.kind}`, row.rawAmount || "金额未知");
        if (row.kind === "unknown") amountCell.setAttribute("title", "无法从台账文字中确认人民币实扣金额；不会计入人民币合计。");
        tr.append(amountCell);
        tbody.append(tr);
      }
      table.append(thead, tbody);
      wrap.append(table);
      details.append(wrap);
    }

    picker.addEventListener("change", render);
    render();
    return true;
  }

  const api = { parseCnyAmount, parseLedgerRows, availableMonths, summarizeMonth, comparePrevious, readLedgerTable, mount };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => mount(document), { once: true });
    else mount(document);
  }
})();
