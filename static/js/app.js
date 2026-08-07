"use strict";

let calendar = null;
let selectedId = null;
let selectedData = null;
let notes = [{ numero_nota: "", volumes: 0 }];
let currentNote = 0;
let suppliersCache = [];
let selectedCalendarDate = new Date().toLocaleDateString("sv-SE");
let pendingSupplierGroups = [];
let processedSupplierCnpjs = [];
let activeTreatment = null;
let treatmentCache = [];

const $ = selector => document.querySelector(selector);
const form = $("#appointmentForm");
const formDialog = $("#formDialog");
const detailDialog = $("#detailDialog");
const reportDialog = $("#reportDialog");
const suppliersDialog = $("#suppliersDialog");
const supplierProfileDialog = $("#supplierProfileDialog");

const escapeHtml = value => String(value ?? "").replace(/[&<>'"]/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[char]));
const brDate = value => value ? new Date(`${value}T12:00:00`).toLocaleDateString("pt-BR") : "-";
const filePath = value => String(value ?? "").split("/").map(encodeURIComponent).join("/");


function updateFixedEnd() {
  const start = $("#horarioInicio").value;
  if (!start) { $("#horarioFim").value = ""; return; }
  const hour = Number(start.slice(0,2)) + 1;
  $("#horarioFim").value = `${String(hour).padStart(2,"0")}:00`;
}

function chooseSupplierGroup(group) {
  $("#selectedSupplierCnpj").value = group.cnpj;
  $("#fornecedor").value = group.razao_social;
  notes = group.notas.map(note => ({numero_nota:String(note.numero_nota), volumes:Number(note.volumes||0), volumes_identificados:Boolean(note.volumes_identificados)}));
  $("#quantidadeNotas").value = notes.length;
  currentNote = 0; renderWizard();
}

function setMessage(text, type) { $("#message").textContent = text; $("#message").className = `message ${type}`; }
function hideMessage() { $("#message").className = "message hidden"; }
function requestedQuantity() { const n = parseInt($("#quantidadeNotas").value, 10); return Number.isFinite(n) ? Math.max(1, Math.min(120, n)) : 1; }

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
  $("#currentNoteVolumes").value = String(Number(note.volumes || 0));
  const completed = notes.filter(item => item.numero_nota.trim()).length;
  const percent = Math.round((completed / total) * 100);
  $("#wizardProgress").textContent = `${percent}% concluído`;
  $("#wizardBar").style.width = `${percent}%`;
  $("#previousNote").disabled = currentNote === 0;
  $("#nextNote").textContent = currentNote === total - 1 ? "Concluir notas" : "Salvar e próxima";
  $("#noteSummary").innerHTML = notes.map((item, i) => `<button type="button" class="note-chip ${i === currentNote ? "active" : ""} ${item.numero_nota ? "done" : ""}" data-index="${i}">${i + 1}</button>`).join("");
  $("#hiddenNotes").innerHTML = notes.map(item => `<input type="hidden" name="numero_nota[]" value="${escapeHtml(item.numero_nota)}"><input type="hidden" name="volumes_nota[]" value="${Number(item.volumes || 0)}">`).join("");
  document.querySelectorAll(".note-chip").forEach(button => button.onclick = () => { saveCurrentNote(); currentNote = Number(button.dataset.index); renderWizard(); });
}

function resizeNotes() {
  const quantity = requestedQuantity();
  $("#quantidadeNotas").value = quantity;
  while (notes.length < quantity) notes.push({ numero_nota: "", volumes: 0 });
  if (notes.length > quantity) notes = notes.slice(0, quantity);
  currentNote = Math.min(currentNote, quantity - 1);
  renderWizard();
  const today = new Date();
  const end = today.toISOString().slice(0,10);
  const start = new Date(today); start.setDate(today.getDate() - 6);
  $("#dashboardStart").value = start.toISOString().slice(0,10);
  $("#dashboardEnd").value = end;
  checkSuggestion();
}

function toggleType() {
  const other = $("#outroTipo").checked;
  form.classList.toggle("other-mode", other);
  $("#tipoAgendamento").value = other ? "outro" : "notas";
  $("#fornecedor").required = !other;
  $("#quantidadeNotas").required = !other;
  $("#observacao").required = other;
  $("#observacaoObrigatoria").textContent = other ? "*" : "";
  if (other) { $("#suggestion").classList.add("hidden"); $("#xmlPreview").classList.add("hidden"); }
  else { renderWizard(); checkSuggestion(); }
}

async function checkSuggestion() {
  if ($("#outroTipo").checked || !$("#dataAgendada").value) return;
  const params = new URLSearchParams({ data: $("#dataAgendada").value, quantidade_notas: requestedQuantity() });
  const response = await fetch(`/api/sugestao?${params}`);
  if (!response.ok) return;
  const data = await response.json();
  const useButton = data.sugestao_data !== $("#dataAgendada").value ? `<button type="button" class="btn btn-soft" id="useSuggestion">Usar ${brDate(data.sugestao_data)}</button>` : "";
  $("#suggestion").innerHTML = `<strong>${data.nivel === "ok" ? "Distribuição adequada" : "Sugestão operacional"}</strong><br>${escapeHtml(data.mensagem)} ${useButton}`;
  $("#suggestion").className = `suggestion ${data.nivel}`;
  const use = $("#useSuggestion");
  if (use) use.onclick = () => { $("#dataAgendada").value = data.sugestao_data; checkSuggestion(); };
}

async function previewXmls() {
  const files = [...$("#xmlFiles").files];
  $("#xmlCount").textContent = `${files.length} arquivo(s) selecionado(s)`;
  if (!files.length || $("#outroTipo").checked) { $("#xmlPreview").classList.add("hidden"); return; }
  const body = new FormData();
  files.forEach(file => body.append("xml", file));
  const response = await fetch("/api/xml/pre-analise", { method: "POST", body });
  const result = await response.json();
  if (!response.ok) { $("#xmlPreview").innerHTML = `<strong>Erro na leitura dos XMLs</strong><p>${escapeHtml(result.mensagem)}</p>`; $("#xmlPreview").className = "xml-preview error"; return; }
  notes = result.grupos.flatMap(group => group.notas.map(note => ({
    numero_nota: String(note.numero_nota || "").trim(),
    volumes: Number.isFinite(Number(note.volumes)) ? Number(note.volumes) : 0,
    volumes_identificados: Boolean(note.volumes_identificados)
  })));

  if (!notes.length) notes = [{ numero_nota: "", volumes: 0, volumes_identificados: false }];

  $("#quantidadeNotas").value = notes.length;
  pendingSupplierGroups = result.grupos;
  if (result.grupos.length === 1) {
    chooseSupplierGroup(result.grupos[0]);
  } else {
    $("#xmlPreview").className = "xml-preview";
  }

  currentNote = 0;
  renderWizard();
  $("#currentNoteVolumes").value = String(notes[0].volumes ?? 0);
  checkSuggestion();
  $("#xmlPreview").innerHTML = `<strong>Pré-análise dos XMLs</strong><p>${result.total_fornecedores} fornecedor(es)${result.total_fornecedores > 1 ? " encontrados. Escolha qual agendar primeiro." : ""}</p><div class="supplier-choice">${result.grupos.map(group => `<button type="button" class="supplier-choice-btn" data-cnpj="${group.cnpj}">${escapeHtml(group.razao_social)} · ${group.notas.length} NF</button>`).join("")}</div><p>${result.total_fornecedores} fornecedor(es) e ${result.total_notas} nota(s) identificados.</p><div class="xml-groups">${result.grupos.map(group => `<div class="xml-group-card"><strong>${escapeHtml(group.razao_social)}</strong><span>CNPJ: ${escapeHtml(group.cnpj_formatado || group.cnpj)}</span><span>${group.notas.length} nota(s) · ${group.total_volumes} volume(s)</span><div class="xml-note-list">${group.notas.map(note => `<span class="xml-note-row">NF ${escapeHtml(note.numero_nota)}: <strong>${Number(note.volumes || 0)} volume(s)</strong>${note.volumes_identificados ? "" : ' <em class="warn">volume não informado no XML</em>'}${note.tem_oc ? "" : ' <em class="warn">sem OC</em>'}</span>`).join("")}</div><span class="${group.xml_sem_oc.length ? "warn" : "ok"}">${group.xml_sem_oc.length ? `${group.xml_sem_oc.length} XML sem OC` : "OC identificada"}</span></div>`).join("")}</div>`;
  $("#xmlPreview").className = "xml-preview";
  document.querySelectorAll(".supplier-choice-btn").forEach(button => button.onclick = () => { const group=result.grupos.find(item => item.cnpj===button.dataset.cnpj); chooseSupplierGroup(group); document.querySelectorAll(".supplier-choice-btn").forEach(el=>el.classList.remove("active")); button.classList.add("active"); });
}

function resetForm(keepBatch = false) {
  form.reset(); hideMessage();
  if (!keepBatch) { processedSupplierCnpjs = []; pendingSupplierGroups = []; }
  $("#processedSupplierCnpjs").value = JSON.stringify(processedSupplierCnpjs);
  activeTreatment = null;
  $("#activeTreatmentId").value = "";
  $("#editingId").value = ""; $("#selectedSupplierCnpj").value = ""; $("#formTitle").textContent = "Novo agendamento";
  $("#statusAgendamento").value = "agendado"; $("#xmlCount").textContent = "Nenhum arquivo selecionado"; $("#ocCount").textContent = "Nenhum arquivo selecionado";
  $("#xmlPreview").classList.add("hidden"); notes = [{ numero_nota: "", volumes: 0 }]; currentNote = 0; $("#quantidadeNotas").value = 1;
}


function openTreatedScheduling(item, dateString = selectedCalendarDate, startTime = "") {
  openNew(dateString);
  activeTreatment = item;
  $("#activeTreatmentId").value = String(item.id);
  $("#formTitle").textContent = `Agendar NF tratada ${item.numero_nota}`;
  $("#fornecedor").value = item.fornecedor;
  $("#fornecedor").readOnly = true;
  notes = [{numero_nota: String(item.numero_nota), volumes: Number(item.volumes || 0), volumes_identificados: true}];
  $("#quantidadeNotas").value = 1;
  currentNote = 0;
  renderWizard();
  $("#currentNoteNumber").readOnly = true;
  if (startTime) { $("#horarioInicio").value = startTime; updateFixedEnd(); }
  const storedXml = item.xml_arquivos?.length
    ? ` XML armazenado: ${item.xml_arquivos[0].nome}.`
    : " XML antigo sem arquivo persistido: execute a pré-análise do XML uma única vez.";
  setMessage(`Tratativa carregada do banco.${storedXml}`, item.xml_arquivos?.length ? "success" : "error");
}

function openNew(dateString) {
  resetForm();
  $("#fornecedor").readOnly = false;
  $("#currentNoteNumber").readOnly = false;
  $("#dataAgendada").value = dateString || new Date().toISOString().slice(0, 10);
  $("#horarioInicio").value = ""; updateFixedEnd();
  toggleType(); formDialog.showModal();
}

function openEdit(item) {
  resetForm();
  $("#editingId").value = item.id; $("#formTitle").textContent = `Editar agendamento #${item.id}`;
  $("#dataAgendada").value = item.data_agendada; $("#horarioInicio").value = item.hora_agendada || item.horario_inicio || "08:00";
  $("#horarioFim").value = item.horario_fim || ""; $("#statusAgendamento").value = item.status || "agendado";
  $("#fornecedor").value = item.fornecedor || ""; $("#observacao").value = item.observacao || ""; $("#outroTipo").checked = item.tipo_agendamento === "outro";
  if (item.tipo_agendamento !== "outro") { notes = (item.notas || []).map(note => ({ numero_nota: note.numero_nota, volumes: note.volumes || 0 })); if (!notes.length) notes = [{ numero_nota: "", volumes: 0 }]; $("#quantidadeNotas").value = notes.length; }
  currentNote = 0; toggleType(); renderWizard(); detailDialog.close(); formDialog.showModal();
}

async function loadOccupancy(reference) {
  const response = await fetch(`/api/ocupacao-horarios?data=${reference}`);
  if (!response.ok) return;
  const slots = await response.json();
  $("#scheduleOccupancy").innerHTML = slots.map(slot => `<button type="button" class="slot ${slot.ocupado ? "occupied" : "available"}" data-start="${slot.inicio}" data-end="${slot.fim}"><strong>${slot.inicio}–${slot.fim}</strong><span>${slot.ocupado ? `${slot.notas} nota(s)` : "Disponível"}</span></button>`).join("");
  document.querySelectorAll(".slot.available").forEach(slot => slot.onclick = () => { openNew(selectedCalendarDate); $("#horarioInicio").value = slot.dataset.start; updateFixedEnd(); });
}

async function loadRanking(reference) {
  const response = await fetch(`/api/ranking-fornecedores?data=${reference}`);
  if (!response.ok) return;
  const ranking = await response.json();
  if (!$("#supplierRanking")) return;
  $("#supplierRanking").innerHTML = ranking.length ? ranking.slice(0,3).map(item => `<div class="ranking-row"><strong>${item.posicao}. ${escapeHtml(item.fornecedor)}</strong><span>${item.notas} notas · ${item.volumes} volumes</span></div>`).join("") : '<p class="empty">Sem dados no mês.</p>';
}

async function loadIndicators(reference) {
  const response = await fetch(`/api/indicadores?data=${reference}`);
  if (!response.ok) return;
  const data = await response.json();
  await Promise.all([loadOccupancy(reference), loadRanking(reference)]);
  $("#weekCards").innerHTML = data.semana.carga_semana.map(item => `<div class="day-card"><div><strong>${item.dia}</strong><span>${brDate(item.data)} · ${item.agendamentos} agendamento(s)</span></div><div class="day-loads"><div class="load-pill ${item.notas > 100 ? "high" : ""}">${item.notas} nota(s)</div><div class="volume-pill">${item.volumes || 0} volume(s)</div></div></div>`).join("");
}

async function queryDashboard(event) {
  event.preventDefault();
  const start = $("#dashboardStart").value;
  const end = $("#dashboardEnd").value;
  const message = $("#dashboardQueryMessage");
  if (!start || !end) { message.textContent = "Informe a data inicial e a data final."; message.className = "dashboard-query-message error"; return; }
  message.textContent = "Consultando período..."; message.className = "dashboard-query-message";
  try {
    const response = await fetch(`/api/consulta-painel?inicio=${encodeURIComponent(start)}&fim=${encodeURIComponent(end)}`);
    const data = await response.json();
    if (!response.ok) { message.textContent = data.mensagem || "Não foi possível consultar o período."; message.className = "dashboard-query-message error"; return; }
    const values = data.indicadores;
    $("#queryNotes").textContent = values.notas;
    $("#queryAverage").textContent = Number(values.media_notas_dia_util || 0).toLocaleString("pt-BR");
    $("#queryBusinessDays").textContent = `${data.dias_uteis} dia(s) útil(eis)`;
    $("#queryAppointments").textContent = values.agendamentos;
    $("#queryVolumes").textContent = values.volumes;
    $("#queryMovementDays").textContent = values.dias_movimento;
    $("#queryMaxNotes").textContent = values.maior_carga_notas;
    $("#queryCapacity").textContent = values.capacidade_ideal_dia;
    $("#queryLimit").textContent = values.limite_dia;
    $("#dashboardPeriodTitle").textContent = `${brDate(data.inicio)} a ${brDate(data.fim)}`;
    $("#queryDailyLoads").innerHTML = data.carga_diaria.length ? `<h3>Carga por dia no período</h3>${data.carga_diaria.map(item => `<div class="query-day-row"><strong>${brDate(item.data_agendada)}</strong><span>${item.agendamentos} agendamento(s)</span><span>${item.notas} nota(s)</span><span>${item.volumes} volume(s)</span></div>`).join("")}` : '<p class="empty">Nenhum agendamento válido no período pesquisado.</p>';
    $("#dashboardResults").hidden = false;
    message.textContent = "Consulta concluída. Os resultados foram revelados abaixo."; message.className = "dashboard-query-message success";
    $("#dashboardResults").scrollIntoView({behavior:"smooth", block:"start"});
  } catch (error) {
    console.error(error); message.textContent = `Falha na consulta: ${error.message || error}`; message.className = "dashboard-query-message error";
  }
}

function clearDashboardQuery() {
  $("#dashboardQueryForm").reset();
  $("#dashboardResults").hidden = true;
  $("#queryDailyLoads").innerHTML = "";
  $("#dashboardQueryMessage").textContent = "Informe o período para revelar notas, volumes, agendamentos e capacidade.";
  $("#dashboardQueryMessage").className = "dashboard-query-message";
}

function fileLinks(files) { return files?.length ? files.map(file => `<a class="file-link" href="/uploads/${filePath(file.path)}">${escapeHtml(file.nome)}</a>`).join("") : "Não anexado"; }

function showDetail(event) {
  selectedId = event.id; selectedData = event.extendedProps;
  const p = selectedData; const other = p.tipo_agendamento === "outro";
  const rows = other ? "" : (p.notas || []).map((note, i) => `<div class="detail-item"><span>Nota ${i + 1}</span><strong>${escapeHtml(note.numero_nota)} · ${note.volumes} volume(s)</strong><small>OC: ${note.tem_oc ? escapeHtml(note.ordem_compra || "Sim") : "Não identificada"}</small></div>`).join("");
  $("#detailContent").innerHTML = `<div class="detail-grid"><div class="detail-item"><span>Data</span><strong>${brDate(p.data_agendada)}</strong></div><div class="detail-item"><span>Hora</span><strong>${escapeHtml(p.hora_agendada || p.horario_inicio || "-")}</strong></div><div class="detail-item"><span>Status</span><strong>${escapeHtml(p.status || "agendado")}</strong></div><div class="detail-item"><span>Tipo</span><strong>${other ? "Outro agendamento" : "Recebimento"}</strong></div>${other ? "" : `<div class="detail-item full"><span>Fornecedor</span><strong>${escapeHtml(p.fornecedor)}</strong><small>${escapeHtml(p.fornecedor_cnpj_formatado || "")}</small></div>${rows}`}<div class="detail-item full"><span>XMLs</span><strong class="file-list">${fileLinks(p.xml_arquivos)}</strong></div><div class="detail-item full"><span>Ordens de compra e PDFs</span><strong class="file-list">${fileLinks(p.oc_arquivos)}</strong></div><div class="detail-item full"><span>Observação</span><strong>${escapeHtml(p.observacao || "Sem observação")}</strong></div></div>`;
  detailDialog.showModal();
}

async function submitForm(event) {
  event.preventDefault(); hideMessage();

  if (activeTreatment) {
    const startTime = $("#horarioInicio").value;
    if (!startTime) { setMessage("Selecione um horário fixo.", "error"); return; }
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true; button.textContent = "Agendando...";
    try {
      const response = await fetch(`/api/tratativas-oc/${activeTreatment.id}/agendar`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({data_agendada: $("#dataAgendada").value, horario_inicio: startTime, observacao: $("#observacao").value})
      });
      const data = await response.json();
      if (!response.ok) { setMessage(data.mensagem || "Não foi possível agendar.", "error"); return; }
      setMessage(data.mensagem, "success");
      calendar.refetchEvents();
      await Promise.all([loadIndicators($("#dataAgendada").value), loadCollections(), loadOccupancy($("#dataAgendada").value)]);
      activeTreatment = null;
      setTimeout(() => formDialog.close(), 500);
    } catch (error) {
      console.error(error);
      setMessage(`Falha de comunicação com o servidor: ${error.message || error}`, "error");
    } finally {
      button.disabled = false; button.textContent = "Salvar agendamento";
    }
    return;
  }
  if (!$("#outroTipo").checked && !$("#xmlFiles").files.length) { saveCurrentNote(); const incomplete = notes.findIndex(item => !item.numero_nota.trim()); if (incomplete >= 0) { currentNote = incomplete; renderWizard(); setMessage(`Preencha a nota ${incomplete + 1} antes de salvar.`, "error"); return; } }
  renderWizard();
  const button = form.querySelector('button[type="submit"]'); button.disabled = true; button.textContent = "Salvando...";
  const id = $("#editingId").value;
  try {
    const response = await fetch(id ? `/api/agendamentos/${id}` : "/api/agendamentos", { method: id ? "PUT" : "POST", body: new FormData(form) });
    const data = await response.json();
    if (!response.ok) {
      setMessage(data.mensagem || "Não foi possível salvar.", "error");
      if (data.requer_tratativa_oc) { formDialog.close(); await loadCollections(); $("#collectionsDialog").showModal(); }
      return;
    }
    setMessage(data.mensagem, "success"); calendar.refetchEvents(); await Promise.all([loadIndicators($("#dataAgendada").value), loadCollections()]);
    processedSupplierCnpjs = Array.isArray(data.cnpjs_processados) ? data.cnpjs_processados : processedSupplierCnpjs;
    $("#processedSupplierCnpjs").value = JSON.stringify(processedSupplierCnpjs);
    if (data.ha_fornecedores_pendentes && data.fornecedores_pendentes.length) {
      pendingSupplierGroups = data.fornecedores_pendentes;
      const nextGroup = pendingSupplierGroups[0];
      chooseSupplierGroup(nextGroup);
      $("#horarioInicio").value = ""; updateFixedEnd();
      setMessage(`Fornecedor salvo. Agora agende ${nextGroup.razao_social}.`, "success");
      await loadOccupancy($("#dataAgendada").value);
    } else {
      pendingSupplierGroups = [];
      processedSupplierCnpjs = [];
      $("#processedSupplierCnpjs").value = "[]";
      setMessage("Todos os fornecedores foram agendados.", "success");
      setTimeout(() => formDialog.close(), 500);
    }
  } catch (error) { console.error(error); setMessage("Falha de comunicação com o servidor.", "error"); }
  finally { button.disabled = false; button.textContent = "Salvar agendamento"; }
}

async function loadSuppliers() {
  const response = await fetch("/api/fornecedores"); suppliersCache = response.ok ? await response.json() : [];
  renderSuppliers(suppliersCache);
}
function renderSuppliers(list) {
  $("#suppliersList").innerHTML = list.length ? list.map(item => `<button type="button" class="supplier-card" data-id="${item.id}"><strong>${escapeHtml(item.razao_social)}</strong><span>${escapeHtml(item.cnpj_formatado)}</span><span>${item.total_notas} notas · ${item.total_agendamentos} agendamento(s) · ${item.total_volumes} volumes</span><span>Próxima data: ${brDate(item.proximo_agendamento)}</span></button>`).join("") : '<p class="empty">Nenhum fornecedor encontrado.</p>';
  document.querySelectorAll(".supplier-card").forEach(card => card.onclick = () => openSupplierProfile(card.dataset.id));
}
async function openSupplierProfile(id) {
  const response = await fetch(`/api/fornecedores/${id}`); const data = await response.json();
  if (!response.ok) { alert(data.mensagem || "Fornecedor não encontrado."); return; }
  $("#supplierProfileTitle").textContent = data.fornecedor.razao_social;
  const quality = data.qualidade_documental || {};
  const totalNotes = Number(data.indicadores.total_notas || 0);
  const noOcRate = totalNotes ? ((Number(quality.ocorrencias_sem_oc || 0) / totalNotes) * 100).toFixed(1) : "0.0";
  $("#supplierProfileContent").innerHTML = `<section class="supplier-profile-head"><strong>${escapeHtml(data.fornecedor.razao_social)}</strong><span>CNPJ: ${escapeHtml(data.fornecedor.cnpj_formatado)}</span></section><section class="kpis profile-kpis"><article class="kpi"><span>Total de notas</span><strong>${totalNotes}</strong></article><article class="kpi"><span>Total de volumes</span><strong>${data.indicadores.total_volumes}</strong></article><article class="kpi"><span>Agendamentos</span><strong>${data.indicadores.total_agendamentos}</strong></article><article class="kpi"><span>Próxima data</span><strong>${brDate(data.indicadores.proxima_data)}</strong></article></section><h3>Qualidade documental</h3><section class="kpis documentary-kpis"><article class="kpi warning"><span>Ocorrências sem OC</span><strong>${quality.ocorrencias_sem_oc || 0}</strong></article><article class="kpi"><span>Taxa sobre notas</span><strong>${noOcRate}%</strong></article><article class="kpi"><span>Pendentes</span><strong>${quality.pendentes || 0}</strong></article><article class="kpi"><span>Agendadas após tratativa</span><strong>${quality.agendadas || 0}</strong></article><article class="kpi"><span>Cartas de correção</span><strong>${quality.cartas_correcao || 0}</strong></article><article class="kpi"><span>OCs recebidas</span><strong>${quality.ocs_recebidas || 0}</strong></article><article class="kpi"><span>Recusadas</span><strong>${quality.recusadas || 0}</strong></article><article class="kpi"><span>Tempo médio</span><strong>${quality.horas_medias || 0}h</strong></article></section><h3>Histórico documental</h3><div class="history-list">${(data.historico_documental || []).map(item => `<div class="history-row"><strong>NF ${escapeHtml(item.numero_nota)}</strong><span>${escapeHtml(item.status)}</span><span>${escapeHtml(item.solucao_tipo || "Sem solução")}</span><span>${brDate((item.criado_em || "").slice(0,10))}</span></div>`).join("") || '<p class="empty">Nenhuma ocorrência sem OC registrada.</p>'}</div><h3>Datas agendadas</h3><div class="history-list">${data.agendamentos.map(item => `<div class="history-row"><strong>${brDate(item.data_agendada)} ${escapeHtml(item.hora_agendada || "")}</strong><span>${item.quantidade_notas} nota(s)</span><span>${item.total_volumes} volume(s)</span><span>${escapeHtml(item.status)}</span></div>`).join("")}</div>`;
  supplierProfileDialog.showModal();
}


async function loadCollections() {
  const includeClosed = $("#showClosedTreatments")?.checked ? "?incluir_encerradas=1" : "";
  const response = await fetch(`/api/tratativas-oc${includeClosed}`);
  if (!response.ok) return;
  const items = await response.json();
  treatmentCache = items;
  const pending = items.filter(item => item.status === "pendente");
  const treated = items.filter(item => item.status === "tratado");
  const scheduled = items.filter(item => item.status === "agendado");
  const closed = items.filter(item => ["recusado", "excluido"].includes(item.status));
  $("#collectionKpis").innerHTML = `<span><strong>${pending.length}</strong> aguardando tratativa</span><span><strong>${treated.length}</strong> liberadas</span><span><strong>${scheduled.length}</strong> agendadas</span><span><strong>${closed.length}</strong> encerradas</span>`;
  $("#collectionList").innerHTML = items.length ? items.map(item => `
    <div class="collection-row treatment-${item.status}" draggable="${item.status === "tratado"}" data-id="${item.id}" data-cnpj="${item.fornecedor_cnpj}">
      <div class="treatment-info"><strong>${escapeHtml(item.fornecedor)}</strong><span>NF ${escapeHtml(item.numero_nota)} · ${item.volumes} volume(s) · ${escapeHtml(item.status)}</span><div class="treatment-documents">${item.xml_arquivos?.length ? item.xml_arquivos.map(file => `<a class="file-link xml-badge" href="/uploads/${filePath(file.path)}" target="_blank" rel="noopener">XML · ${escapeHtml(file.nome)}</a>`).join("") : '<span class="missing-file">XML ainda não persistido. Refaça somente a pré-análise uma vez.</span>'}</div>${item.solucao_tipo ? `<small>Solução: ${escapeHtml(item.solucao_tipo)} · ${escapeHtml(item.solucao_detalhe || "")}</small>` : ""}${item.motivo_encerramento ? `<small>Encerramento: ${escapeHtml(item.motivo_encerramento)} · ${escapeHtml(item.encerrado_por || "")}</small>` : ""}</div>
      ${item.status === "pendente" ? `
        <div class="treatment-fields"><select class="solution-type"><option value="">Solução</option><option value="carta_correcao">Carta de Correção</option><option value="ordem_compra">Ordem de Compra</option></select><input class="solution-detail" placeholder="Informe a solução"><input class="solution-owner" placeholder="Responsável"><button type="button" class="btn btn-soft treat-action" data-id="${item.id}">Tratar e liberar</button></div>
        <div class="closure-actions"><button type="button" class="btn btn-reject close-treatment" data-id="${item.id}" data-action="recusar">Recusar</button><button type="button" class="btn btn-danger close-treatment" data-id="${item.id}" data-action="excluir">Excluir da fila</button></div>`
        : item.status === "tratado" ? `<span class="drag-hint">Arraste para uma data ou clique em Agendar</span><button type="button" class="btn btn-primary schedule-treatment" data-cnpj="${item.fornecedor_cnpj}">Agendar</button><div class="closure-actions"><button type="button" class="btn btn-reject close-treatment" data-id="${item.id}" data-action="recusar">Recusar</button><button type="button" class="btn btn-danger close-treatment" data-id="${item.id}" data-action="excluir">Excluir da fila</button></div>`
        : ["recusado","excluido"].includes(item.status) ? `<button type="button" class="btn btn-light reopen-treatment" data-id="${item.id}">Reabrir</button>`
        : '<span class="status-done">Processo concluído</span>'}
    </div>`).join("") : '<p class="empty">Nenhuma nota sem OC.</p>';

  document.querySelectorAll(".treat-action").forEach(button => button.onclick = async () => {
    const row = button.closest(".collection-row");
    const payload = {solucao_tipo: row.querySelector(".solution-type").value, solucao_detalhe: row.querySelector(".solution-detail").value, responsavel: row.querySelector(".solution-owner").value};
    const result = await fetch(`/api/tratativas-oc/${button.dataset.id}`, {method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)});
    const data = await result.json(); alert(data.mensagem); if (result.ok) loadCollections();
  });
  document.querySelectorAll(".close-treatment").forEach(button => button.onclick = async () => {
    const action = button.dataset.action;
    const reason = prompt(action === "recusar" ? "Motivo da recusa:" : "Motivo da exclusão da fila:", "");
    if (!reason) return;
    const responsible = prompt("Responsável pelo encerramento:", "");
    if (!responsible) return;
    if (!confirm(action === "recusar" ? "Confirmar recusa desta nota?" : "Remover esta nota da fila? O histórico será preservado.")) return;
    const result = await fetch(`/api/tratativas-oc/${button.dataset.id}/encerrar`, {method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify({acao:action,motivo:reason,responsavel:responsible})});
    const data = await result.json(); alert(data.mensagem); if (result.ok) loadCollections();
  });
  document.querySelectorAll(".reopen-treatment").forEach(button => button.onclick = async () => {
    const responsible = prompt("Responsável pela reabertura:", ""); if (!responsible) return;
    const result = await fetch(`/api/tratativas-oc/${button.dataset.id}/reabrir`, {method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify({responsavel:responsible})});
    const data = await result.json(); alert(data.mensagem); if (result.ok) loadCollections();
  });
  document.querySelectorAll(".schedule-treatment").forEach(button => button.onclick = () => {
    const item = treatmentCache.find(entry => String(entry.id) === String(button.closest(".collection-row").dataset.id));
    if (!item) { alert("Tratativa não encontrada."); return; }
    openTreatedScheduling(item, selectedCalendarDate);
  });
  if (window.FullCalendar && FullCalendar.Draggable && $("#collectionList")) {
    new FullCalendar.Draggable($("#collectionList"), {itemSelector: '.collection-row[draggable="true"]', eventData: element => ({title: `NF liberada · ${element.dataset.cnpj}`, duration: "01:00", extendedProps: {treatmentId: element.dataset.id}})});
  }
}

$("#prepareNotes").onclick = resizeNotes;
$("#quantidadeNotas").addEventListener("change", resizeNotes);
$("#nextNote").onclick = () => { if (!saveCurrentNote(true)) return; hideMessage(); if (currentNote < notes.length - 1) currentNote += 1; renderWizard(); };
$("#previousNote").onclick = () => { saveCurrentNote(); if (currentNote > 0) currentNote -= 1; renderWizard(); };
$("#horarioInicio").onchange = updateFixedEnd;
$("#refreshCollections").onclick = loadCollections;
$("#showClosedTreatments").onchange = loadCollections;
$("#outroTipo").onchange = toggleType; $("#dataAgendada").onchange = checkSuggestion;
$("#xmlFiles").onchange = previewXmls; $("#ocFiles").onchange = event => $("#ocCount").textContent = `${event.target.files.length} arquivo(s) selecionado(s)`;
form.onsubmit = submitForm;
$("#appendFilesForm").onsubmit = async event => { event.preventDefault(); if (!selectedId) return; const response = await fetch(`/api/agendamentos/${selectedId}/arquivos`, { method: "POST", body: new FormData(event.target) }); const data = await response.json(); alert(data.mensagem || (response.ok ? "Arquivos adicionados." : "Falha ao adicionar.")); if (response.ok) { event.target.reset(); detailDialog.close(); calendar.refetchEvents(); } };
$("#deleteAppointment").onclick = async () => { if (!selectedId || !confirm("Excluir este agendamento e todos os anexos?")) return; const response = await fetch(`/api/agendamentos/${selectedId}`, { method: "DELETE" }); if (response.ok) { detailDialog.close(); calendar.refetchEvents(); loadIndicators(calendar.view.currentStart.toISOString().slice(0, 10)); } };
$("#editAppointment").onclick = () => selectedData && openEdit(selectedData); $("#printAppointment").onclick = () => window.print();
$("#openForm").onclick = () => openNew(); $("#openReport").onclick = () => reportDialog.showModal();
$("#openSuppliers").onclick = async () => { await loadSuppliers(); suppliersDialog.showModal(); };
const openCollectionsDialog = async () => { await loadCollections(); $("#collectionsDialog").showModal(); };
$("#openCollections").onclick = openCollectionsDialog;
$("#openCollectionsSummary").onclick = openCollectionsDialog;
$("#supplierSearch").oninput = event => { const term = event.target.value.toLowerCase().replace(/\D/g, ""); const raw = event.target.value.toLowerCase(); renderSuppliers(suppliersCache.filter(item => item.razao_social.toLowerCase().includes(raw) || item.cnpj.includes(term))); };
$("#reportForm").onsubmit = event => { event.preventDefault(); const data = new FormData(event.target); const format = data.get("formato") || "csv"; data.delete("formato"); const type = data.get("tipo") || "agendamentos"; data.delete("tipo"); data.delete("formato");
  const routes = {agendamentos:"/relatorio.agendamentos.csv", fornecedores:"/relatorio.fornecedores.csv", ranking:"/relatorio.ranking.csv", nivelamento:"/relatorio.nivelamento.csv", cobrancas:"/relatorio.cobrancas.csv"};
  window.location.assign(`${routes[type]}?${new URLSearchParams(data)}`); reportDialog.close(); };
document.querySelectorAll(".close").forEach(button => button.onclick = () => formDialog.close());
document.querySelectorAll(".close-detail").forEach(button => button.onclick = () => detailDialog.close());
document.querySelectorAll(".close-report").forEach(button => button.onclick = () => reportDialog.close());
document.querySelectorAll(".close-suppliers").forEach(button => button.onclick = () => suppliersDialog.close());
document.querySelectorAll(".close-supplier-profile").forEach(button => button.onclick = () => supplierProfileDialog.close());
document.querySelectorAll(".close-collections").forEach(button => button.onclick = () => $("#collectionsDialog").close());

$("#dashboardQueryForm").onsubmit = queryDashboard;
$("#clearDashboardQuery").onclick = clearDashboardQuery;
$("#hideDashboardResults").onclick = () => { $("#dashboardResults").hidden = true; $("#dashboardQueryMessage").textContent = "Resultados ocultados. Consulte novamente ou ajuste o período."; };

document.addEventListener("DOMContentLoaded", () => {
  renderWizard();
  if (typeof FullCalendar === "undefined") { document.querySelector("#calendar").innerHTML = '<div class="message error">FullCalendar não carregou. Verifique o acesso ao CDN.</div>'; return; }
  calendar = new FullCalendar.Calendar($("#calendar"), {
    editable: true, droppable: true, eventStartEditable: true, eventDurationEditable: true,
    locale: "pt-br", initialView: "dayGridMonth", height: "auto", firstDay: 1, dayMaxEvents: 3,
    headerToolbar: { left: "prev,next today", center: "title", right: "dayGridMonth,timeGridWeek" },
    buttonText: { today: "Hoje", month: "Mês", week: "Semana" }, dayHeaderFormat: { weekday: "long" },
    allDaySlot: false, slotMinTime: "07:00:00", slotMaxTime: "19:00:00", slotDuration: "01:00:00",
    events: "/api/agendamentos",
    drop: info => {
      info.draggedEl.remove();
      selectedCalendarDate = info.dateStr.slice(0,10);
      const treatmentId = info.draggedEl.dataset.id;
      const item = treatmentCache.find(entry => String(entry.id) === String(treatmentId));
      if (!item) { alert("Tratativa não encontrada. Atualize o painel."); return; }
      const droppedTime = info.date.getHours() >= 7 && info.date.getHours() < 19 ? `${String(info.date.getHours()).padStart(2,"0")}:00` : "";
      openTreatedScheduling(item, selectedCalendarDate, droppedTime);
    },
    eventDrop: async info => {
      const start = info.event.start;
      const end = info.event.end || new Date(start.getTime() + 3600000);
      const payload = { data_agendada: start.toLocaleDateString("sv-SE"), horario_inicio: start.toTimeString().slice(0,5), horario_fim: end.toTimeString().slice(0,5) };
      const response = await fetch(`/api/agendamentos/${info.event.id}/reagendar`, { method: "PATCH", headers: {"Content-Type":"application/json"}, body: JSON.stringify(payload) });
      const result = await response.json();
      if (!response.ok) { info.revert(); alert(result.mensagem); } else { loadIndicators(payload.data_agendada); }
    },
    eventResize: async info => {
      const start = info.event.start, end = info.event.end;
      const payload = { data_agendada: start.toLocaleDateString("sv-SE"), horario_inicio: start.toTimeString().slice(0,5), horario_fim: end.toTimeString().slice(0,5) };
      const response = await fetch(`/api/agendamentos/${info.event.id}/reagendar`, { method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload) });
      const result = await response.json(); if (!response.ok) { info.revert(); alert(result.mensagem); }
    },
    dateClick: async info => {
      selectedCalendarDate = info.dateStr;
      document.querySelectorAll(".fc-daygrid-day").forEach(element => element.classList.remove("selected-day"));
      info.dayEl.classList.add("selected-day");
      await loadOccupancy(selectedCalendarDate);
      openNew(selectedCalendarDate);
      setMessage("Data selecionada. Escolha um dos horários fixos disponíveis no painel ou no campo Horário fixo.", "success");
    }, eventClick: info => showDetail(info.event),
    datesSet: info => loadIndicators(info.view.currentStart.toISOString().slice(0, 10))
  });
  calendar.render(); loadOccupancy(selectedCalendarDate);
});
