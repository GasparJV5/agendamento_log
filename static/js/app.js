"use strict";
let calendar = null;
let selectedId = null;
let notes = [{ numero_nota: "", volumes: 0 }];
let currentNote = 0;

const $ = selector => document.querySelector(selector);
const form = $("#appointmentForm");
const formDialog = $("#formDialog");
const detailDialog = $("#detailDialog");
const reportDialog = $("#reportDialog");
const escapeHtml = value => String(value ?? "").replace(/[&<>'"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[c]));
const brDate = value => value ? new Date(`${value}T12:00:00`).toLocaleDateString("pt-BR") : "-";
const filePath = value => String(value ?? "").split("/").map(encodeURIComponent).join("/");

function setMessage(text, type) { $("#message").textContent = text; $("#message").className = `message ${type}`; }
function hideMessage() { $("#message").className = "message hidden"; }

function requestedQuantity() {
  const raw = parseInt($("#quantidadeNotas").value, 10);
  return Number.isFinite(raw) ? Math.max(1, Math.min(100, raw)) : 1;
}

function resizeNotes() {
  const quantity = requestedQuantity();
  $("#quantidadeNotas").value = quantity;
  while (notes.length < quantity) notes.push({ numero_nota: "", volumes: 0 });
  if (notes.length > quantity) notes = notes.slice(0, quantity);
  currentNote = Math.min(currentNote, quantity - 1);
  renderWizard();
  checkSuggestion();
}

function saveCurrentNote(showError = false) {
  const number = $("#currentNoteNumber").value.trim();
  const volumes = parseInt($("#currentNoteVolumes").value || "0", 10);
  if (showError && !number) { setMessage(`Informe o número da nota ${currentNote + 1}.`, "error"); return false; }
  if (showError && (!Number.isFinite(volumes) || volumes < 0)) { setMessage(`Informe os volumes da nota ${currentNote + 1}.`, "error"); return false; }
  notes[currentNote] = { numero_nota: number, volumes: Number.isFinite(volumes) ? volumes : 0 };
  return true;
}

function renderWizard() {
  const total = notes.length;
  const note = notes[currentNote] || { numero_nota: "", volumes: 0 };
  $("#wizardTitle").textContent = `Nota ${currentNote + 1} de ${total}`;
  $("#currentNoteNumber").value = note.numero_nota;
  $("#currentNoteVolumes").value = note.volumes;
  const completed = notes.filter(n => n.numero_nota.trim()).length;
  const percent = Math.round((completed / total) * 100);
  $("#wizardProgress").textContent = `${percent}% concluído`;
  $("#wizardBar").style.width = `${percent}%`;
  $("#previousNote").disabled = currentNote === 0;
  $("#nextNote").textContent = currentNote === total - 1 ? "Concluir notas" : "Salvar e próxima";
  $("#noteSummary").innerHTML = notes.map((n, i) => `<button type="button" class="note-chip ${i === currentNote ? "active" : ""} ${n.numero_nota ? "done" : ""}" data-index="${i}">${i + 1}</button>`).join("");
  $("#hiddenNotes").innerHTML = notes.map(n => `<input type="hidden" name="numero_nota[]" value="${escapeHtml(n.numero_nota)}"><input type="hidden" name="volumes_nota[]" value="${Number(n.volumes || 0)}">`).join("");
  document.querySelectorAll(".note-chip").forEach(button => button.onclick = () => { saveCurrentNote(); currentNote = Number(button.dataset.index); renderWizard(); });
}

function toggleType() {
  const other = $("#outroTipo").checked;
  form.classList.toggle("other-mode", other);
  $("#tipoAgendamento").value = other ? "outro" : "notas";
  $("#fornecedor").required = !other;
  $("#quantidadeNotas").required = !other;
  $("#observacao").required = other;
  $("#observacaoObrigatoria").textContent = other ? "*" : "";
  if (!other) { renderWizard(); checkSuggestion(); } else { $("#suggestion").classList.add("hidden"); }
}

async function checkSuggestion() {
  if ($("#outroTipo").checked || !$("#dataAgendada").value) return;
  const params = new URLSearchParams({ data: $("#dataAgendada").value, quantidade_notas: requestedQuantity() });
  const response = await fetch(`/api/sugestao?${params}`);
  if (!response.ok) return;
  const data = await response.json();
  const use = data.sugestao_data !== $("#dataAgendada").value ? `<button type="button" class="btn btn-soft" id="useSuggestion">Usar ${brDate(data.sugestao_data)}</button>` : "";
  $("#suggestion").innerHTML = `<strong>${data.nivel === "ok" ? "Distribuição adequada" : "Sugestão operacional"}</strong><br>${escapeHtml(data.mensagem)} ${use}`;
  $("#suggestion").classList.remove("hidden");
  if ($("#useSuggestion")) $("#useSuggestion").onclick = () => { $("#dataAgendada").value = data.sugestao_data; checkSuggestion(); };
}

function openNew(dateString) {
  form.reset(); hideMessage(); notes = [{ numero_nota: "", volumes: 0 }]; currentNote = 0;
  $("#quantidadeNotas").value = 1; $("#dataAgendada").value = dateString || new Date().toISOString().slice(0, 10);
  $("#xmlCount").textContent = "Nenhum arquivo selecionado"; $("#ocCount").textContent = "Nenhum arquivo selecionado";
  toggleType(); formDialog.showModal();
}

async function loadIndicators(reference) {
  const data = await (await fetch(`/api/indicadores?data=${reference}`)).json();
  $("#periodo").textContent = `Semana de ${data.periodo}`; $("#kpiNotas").textContent = data.notas; $("#kpiMedia").textContent = data.media_notas_dia_util.toLocaleString("pt-BR"); $("#kpiAgendamentos").textContent = data.agendamentos; $("#kpiVolumes").textContent = data.volumes;
  const max = Math.max(...data.carga_semana.map(x => x.notas), 1);
  $("#weekCards").innerHTML = data.carga_semana.map(x => `<div class="day-card"><div><strong>${x.dia}</strong><span>${brDate(x.data)} · ${x.agendamentos} agendamento(s)</span></div><div class="load-pill ${x.notas >= max && x.notas > 0 ? "high" : ""}">${x.notas} nota(s)</div></div>`).join("");
}

function fileLinks(files) { return files.length ? files.map(f => `<a class="file-link" href="/uploads/${filePath(f.path)}">${escapeHtml(f.nome)}</a>`).join("") : "Não anexado"; }
function showDetail(event) {
  selectedId = event.id; const p = event.extendedProps; const other = p.tipo_agendamento === "outro";
  const noteRows = other ? "" : p.notas.map((n, i) => `<div class="detail-item"><span>Nota ${i + 1}</span><strong>${escapeHtml(n.numero_nota)} · ${n.volumes} volume(s)</strong></div>`).join("");
  $("#detailContent").innerHTML = `<div class="detail-grid"><div class="detail-item"><span>Data</span><strong>${brDate(p.data_agendada)}</strong></div><div class="detail-item"><span>Tipo</span><strong>${other ? "Outro agendamento" : "Recebimento"}</strong></div>${other ? "" : `<div class="detail-item full"><span>Fornecedor</span><strong>${escapeHtml(p.fornecedor)}</strong></div>${noteRows}`}<div class="detail-item full"><span>XMLs</span><strong class="file-list">${fileLinks(p.xml_arquivos)}</strong></div><div class="detail-item full"><span>Ordens de compra</span><strong class="file-list">${fileLinks(p.oc_arquivos)}</strong></div><div class="detail-item full"><span>Observação</span><strong>${escapeHtml(p.observacao || "Sem observação")}</strong></div></div>`;
  detailDialog.showModal();
}

$("#prepareNotes").onclick = resizeNotes;
$("#quantidadeNotas").addEventListener("change", resizeNotes);
$("#nextNote").onclick = () => { if (!saveCurrentNote(true)) return; hideMessage(); if (currentNote < notes.length - 1) currentNote += 1; renderWizard(); };
$("#previousNote").onclick = () => { saveCurrentNote(); if (currentNote > 0) currentNote -= 1; renderWizard(); };
$("#outroTipo").onchange = toggleType; $("#dataAgendada").onchange = checkSuggestion;
$("#xmlFiles").onchange = e => $("#xmlCount").textContent = `${e.target.files.length} arquivo(s) selecionado(s)`;
$("#ocFiles").onchange = e => $("#ocCount").textContent = `${e.target.files.length} arquivo(s) selecionado(s)`;

form.onsubmit = async event => {
  event.preventDefault(); hideMessage();
  if (!$("#outroTipo").checked) {
    saveCurrentNote();
    const incomplete = notes.findIndex(n => !n.numero_nota.trim());
    if (incomplete >= 0) { currentNote = incomplete; renderWizard(); setMessage(`Preencha a nota ${incomplete + 1} antes de salvar.`, "error"); return; }
  }
  renderWizard(); const button = form.querySelector('button[type="submit"]'); button.disabled = true; button.textContent = "Salvando...";
  try { const response = await fetch("/api/agendamentos", { method: "POST", body: new FormData(form) }); const data = await response.json(); if (!response.ok) { setMessage(data.mensagem || "Não foi possível salvar.", "error"); return; } setMessage(data.mensagem, "success"); calendar.refetchEvents(); await loadIndicators($("#dataAgendada").value); setTimeout(() => formDialog.close(), 600); }
  catch (error) { console.error(error); setMessage("Falha de comunicação com o servidor.", "error"); }
  finally { button.disabled = false; button.textContent = "Salvar agendamento"; }
};

$("#reportForm").onsubmit = event => { event.preventDefault(); const data = new FormData(event.target); const format = data.get("formato") || "csv"; data.delete("formato"); window.location.assign(`/relatorio.${format}?${new URLSearchParams(data)}`); reportDialog.close(); };
$("#deleteAppointment").onclick = async () => { if (!selectedId || !confirm("Excluir este agendamento e todos os anexos?")) return; const response = await fetch(`/api/agendamentos/${selectedId}`, { method: "DELETE" }); if (response.ok) { detailDialog.close(); calendar.refetchEvents(); loadIndicators(calendar.view.currentStart.toISOString().slice(0, 10)); } };
$("#openForm").onclick = () => openNew(); $("#openReport").onclick = () => reportDialog.showModal();
document.querySelectorAll(".close").forEach(b => b.onclick = () => formDialog.close()); document.querySelectorAll(".close-detail").forEach(b => b.onclick = () => detailDialog.close()); document.querySelectorAll(".close-report").forEach(b => b.onclick = () => reportDialog.close());

document.addEventListener("DOMContentLoaded", () => { calendar = new FullCalendar.Calendar($("#calendar"), { locale: "pt-br", initialView: "dayGridMonth", height: "auto", firstDay: 1, dayMaxEvents: 3, headerToolbar: { left: "prev,next today", center: "title", right: "dayGridMonth,timeGridWeek" }, buttonText: { today: "Hoje", month: "Mês", week: "Semana" }, events: "/api/agendamentos", dateClick: info => openNew(info.dateStr), eventClick: info => showDetail(info.event), datesSet: info => loadIndicators(info.view.currentStart.toISOString().slice(0, 10)) }); calendar.render(); });
