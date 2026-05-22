let selectedOutreachIds = [];

function moveStep(step) {
    document.getElementById('step-1').style.display = step === 1 ? 'block' : 'none';
    document.getElementById('step-2').style.display = step === 2 ? 'block' : 'none';
    document.getElementById('step-3').style.display = step === 3 ? 'block' : 'none';
}

function loadOutreachLeads() {
    const list = document.getElementById('outreach-list');
    if (!list) return;
    const raw = document.getElementById('email-leads-data');
    let leads = [];
    try { leads = JSON.parse(raw?.textContent || '[]'); } catch (e) { leads = []; }
    list.innerHTML = '';
    if (!leads.length) {
        list.innerHTML = '<tr><td colspan="3" class="muted" style="text-align:center;">No leads with email addresses found.</td></tr>';
        return;
    }

    const fragment = document.createDocumentFragment();
    
    // Batch render using animation frame or idle callback for UI responsiveness
    const batchSize = 50;
    let index = 0;

    function renderNextBatch() {
        const end = Math.min(index + batchSize, leads.length);
        for (; index < end; index++) {
            const lead = leads[index];
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td><input type="checkbox" class="out-check row-check" value="${lead.id}" onchange="updateOutreachCounter()"></td>
                <td><strong>${lead.business_name}</strong></td>
                <td class="muted">${lead.email}</td>`;
            fragment.appendChild(tr);
        }
        list.appendChild(fragment);
        if (index < leads.length) {
            requestAnimationFrame(renderNextBatch);
        }
    }
    
    renderNextBatch();
}

function updateOutreachCounter() {
    const checks = document.querySelectorAll('.out-check:checked');
    selectedOutreachIds = Array.from(checks).map(c => c.value);
    const counter = document.getElementById('sel-counter');
    if (counter) counter.textContent = `${selectedOutreachIds.length} businesses selected`;
    const nextBtn = document.getElementById('to-step-2');
    if (nextBtn) nextBtn.disabled = selectedOutreachIds.length === 0;
    const all = document.getElementById('outreach-select-all');
    const allChecks = document.querySelectorAll('.out-check');
    if (all) {
        all.checked = allChecks.length > 0 && checks.length === allChecks.length;
        all.indeterminate = checks.length > 0 && checks.length < allChecks.length;
    }
}

function toggleOutreachSelectAll(box) {
    document.querySelectorAll('.out-check').forEach(c => { c.checked = box.checked; });
    updateOutreachCounter();
}

async function generatePreviews() {
    const templateId = document.getElementById('template-select')?.value;
    const campaignId = document.getElementById('campaign-select')?.value;
    const btn = document.getElementById('gen-btn');
    if (!templateId) return alert('Please select a template.');
    btn.disabled = true;
    btn.textContent = 'Preparing previews...';
    try {
        const res = await fetch('/api/generate-previews', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids: selectedOutreachIds, template_id: templateId, campaign_id: campaignId })
        });
        const data = await res.json();
        btn.disabled = false;
        btn.textContent = 'Generate Previews & Review';
        if (data.status === 'success') {
            renderPreviewCards(data.previews);
            moveStep(3);
        } else {
            alert(data.message);
        }
    } catch (e) {
        btn.disabled = false;
        btn.textContent = 'Generate Previews & Review';
        alert('Error connecting to server.');
    }
}

function renderPreviewCards(previews) {
    const container = document.getElementById('preview-cards');
    container.innerHTML = '';
    previews.forEach(p => {
        const card = document.createElement('div');
        card.className = 'card-panel preview-card';
        const safeSubject = (p.subject || '').replace(/"/g, '&quot;');
        let emailSelector = `<input type="hidden" class="final-email" value="${p.emails[0]}"><p class="muted">${p.emails[0]}</p>`;
        if (p.emails.length > 1) {
            emailSelector = `<select class="final-email">${p.emails.map(e => `<option value="${e}">${e}</option>`).join('')}</select>`;
        }
        card.innerHTML = `
            <div data-id="${p.lead_id}">
                <h4>${p.business_name}</h4>
                <label class="small">Recipient Email</label>
                ${emailSelector}
                <input type="text" class="final-subject" value="${safeSubject}">
                <textarea class="final-body">${p.body}</textarea>
            </div>`;
        container.appendChild(card);
    });
}

async function sendFinalOutreach() {
    const tasks = Array.from(document.querySelectorAll('#preview-cards .preview-card > div')).map(div => ({
        lead_id: div.getAttribute('data-id'),
        email: div.querySelector('.final-email').value,
        subject: div.querySelector('.final-subject').value,
        body: div.querySelector('.final-body').value
    }));
    if (!tasks.length) return alert('No emails to send.');
    try {
        const res = await fetch('/api/send-outreach', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tasks })
        });
        const data = await res.json();
        alert(data.message);
        location.reload();
    } catch (e) {
        alert('Error starting outreach queue.');
    }
}

function initEmailOutreach() {
    moveStep(1);
    loadOutreachLeads();
    updateOutreachCounter();
}
