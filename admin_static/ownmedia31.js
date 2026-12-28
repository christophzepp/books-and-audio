/* A catalog hit is never a media URL. The server validates opaque choices anew at every step. */
window.BAownmedia31 = function (line, call, source, row, batch, helpers) {
  'use strict';
  const {add, block, note, button} = helpers;
  const details = add(line, 'details', '', 'podcast-settings');
  add(details, 'summary', 'Eigene Aufnahmen zuordnen');
  note(details, 'Wähle geprüfte Uploads, Aufnahmen aus Beets oder deine verbundene OpenSubsonic-Dateibibliothek. OpenSubsonic benötigt eine direkte HTTPS-Verbindung und ein aktives Übertragungsprofil. Die Suche fragt im Medienfenster nur Metadaten ab. Erst deine Freigabe erlaubt die Übernahme der ausgewählten Dateien.');
  const args = {source, batch, ids: [row.id]};
  const actions = block(details, 'card-actions');
  const body = block(details);
  const localButton = button(actions, 'Passende Originale anzeigen', () => load(false));
  const libraryButton = button(actions, 'Eigene Aufnahmen in OpenSubsonic suchen', () => load(true));
  let revision = 0;
  let confirming = false;

  async function load(library) {
    if (confirming) return;
    const current = ++revision;
    body.replaceChildren();
    note(body, library ? 'OpenSubsonic durchsuchen …' : 'Geprüfte Originale suchen …');
    let available;
    try {
      available = await call(library ? 'delivery_library32' : 'delivery_own_list', args);
    } catch (error) {
      if (current !== revision) return;
      body.replaceChildren();
      throw error;
    }
    if (current !== revision) return;
    body.replaceChildren();
    if (!Array.isArray(available?.rows) || !Number.isInteger(available.limit) || available.limit < 1 ||
        available.rows.some(item => !item || typeof item.token !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(item.token) ||
          (library ? item.origin !== 'subsonic' : item.origin && !['upload', 'beets'].includes(item.origin)))) {
      throw new Error('Quelle oder Zuordnung der eigenen Aufnahmen ist ungültig. Bitte neu suchen.');
    }
    if (!available.rows.length) {
      note(body, library ? 'Keine passende Aufnahme in deiner OpenSubsonic-Bibliothek. Prüfe Künstler, Album und Titel der eigenen Dateien.'
        : 'Kein passendes geprüftes Original. Zuerst eine eigene Aufnahme unter Einzelimporte prüfen und die Tags mit dem Katalog vergleichen.');
      return;
    }
    note(body, (available.limit === 1 ? 'Wähle ein Original.' : 'Wähle bis zu ' + available.limit + ' Originale.') +
      ' Je Position ist eine Aufnahme möglich.');
    const checks = [];
    const releases = new Map();
    for (const item of available.rows) {
      const label = add(body, 'label', '', 'checkbox-label');
      const box = add(label, 'input');
      box.type = 'checkbox';
      box.disabled = item.reserved === true;
      checks.push({box, token: item.token, reserved: box.disabled});
      if (library && box.disabled && item.state === 'review' && item.release34?.proof) {
        releases.set(item.release34.proof, item.release34);
      }
      const state = {queued: 'Vorgemerkt', copying: 'Registrierung läuft', ready: 'Übernommen',
                     review: 'Prüfung im Übertragungsprofil erforderlich'}[item.state];
      add(label, 'span', [
        library ? 'OpenSubsonic' : item.managed ? 'Beets' : 'Upload', item.name, item.artist, item.album,
        item.track ? (item.disc ? 'CD ' + item.disc + ' · ' : '') + 'Titel ' + item.track : '', item.title,
        item.rate ? item.rate + ' Hz' : '', item.bits ? item.bits + ' Bit' : '', item.size ? (item.size / 1048576).toFixed(2) + ' MiB' : '',
        !library && item.checksum ? 'SHA-256 ' + item.checksum.slice(0, 16) + '…' : '',
        item.reserved ? state || 'Bereits in einem Auftrag' : '',
        item.cached34 ? 'Zwischenkopie auf der NVMe · vor Fortsetzung wird sie erneut geprüft' : '',
        library && item.reserved && /^[a-f0-9]{64}$/.test(item.original33) ?
          'SHA-256 der letzten Übernahme ' + item.original33 : ''
      ].filter(Boolean).join(' · '));
    }
    for (const ticket of releases.values()) {
      button(body, 'Fehlgeschlagene Vormerkung aufheben · ' + ticket.title + ' · ' + ticket.job.slice(0,8), async () => {
        if (current !== revision || confirming || details.isConnected === false) return;
        if (!window.confirm(ticket.title + ' · ' + ticket.job.slice(0,8) + '\nVormerkung für den ganzen Auftrag mit ' + ticket.count +
            ' Titeln aufheben? Die Dateien und der Verlauf bleiben erhalten. Für einen neuen Versuch ist eine neue Freigabe nötig.')) return;
        confirming = true;
        try {
          const result = await call('delivery_release34', {...args, release34: ticket, confirm: true});
          if (!result?.released) throw new Error('Vormerkung konnte nicht aufgehoben werden. Bitte erneut prüfen.');
          ++revision;
          body.replaceChildren();
          note(body, 'Vormerkung aufgehoben. Für eine neue Auswahl die Bibliothek erneut durchsuchen.');
        } finally {
          confirming = false;
        }
      });
    }
    if (checks.every(c => c.reserved)) {
      note(body, 'Alle Treffer sind bereits zugeordnet. Den Auftragsstand findest du im Übertragungsprofil.');
      return;
    }
    button(body, 'Auswahl prüfen', async () => {
      if (current !== revision || confirming) return;
      const selection = checks.filter(c => !c.reserved && c.box.checked).map(c => c.token);
      if (!selection.length || selection.length > available.limit) throw new Error('Bitte die angegebene Anzahl beachten.');
      const payload = {...args, [library ? 'library32' : 'own']: selection};
      confirming = true;
      const controls = [localButton, libraryButton, ...checks.filter(c => !c.reserved).map(c => c.box)].filter(Boolean);
      controls.forEach(c => {c.disabled = true;});
      try {
        const preview = await call('delivery_preview', payload);
        if (current !== revision || details.isConnected === false) return;
        const origin = library ? 'aus meiner OpenSubsonic-Dateibibliothek' : 'aus Beets oder meinen Uploads';
        if (!window.confirm('Ich bin zur Übernahme dieser eigenen Aufnahmen ' + origin +
          ' berechtigt. Unabhängige Kopien zur Einzelprüfung vormerken?\n' +
          preview.titles.join('\n') + '\nZiel ' + preview.folder + ' · ' + (preview.size / 1048576).toFixed(2) + ' MiB')) return;
        await call('delivery_confirm', {...payload, key: preview.key, authorized: true});
        ++revision;
        body.replaceChildren();
        note(body, 'Vorgemerkt. Den Status findest du im Übertragungsprofil. Die Originale bleiben unverändert.');
      } finally {
        confirming = false;
        controls.forEach(c => {c.disabled = false;});
      }
    });
  }
};
