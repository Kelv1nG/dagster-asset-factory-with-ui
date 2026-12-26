import { Component, Input, OnChanges } from '@angular/core';
import { api } from '../lib/api.js';

@Component({
  selector: 'wb-sql-checks',
  templateUrl: './sql-checks.component.html',
  styleUrl: './sql-checks.component.css',
})
export class SqlChecksComponent implements OnChanges {
  @Input() config: any;
  @Input() target = '';
  @Input() results: any = {};
  @Input() busy = false;
  @Input() canCheck = false;
  @Input() oncheck: any;
  @Input() onchange: any;
  @Input() month = '';
  @Input() location = '';
  @Input() variant: string | null = null;
  @Input() revision = '';
  @Input() dirty = false;

  newName = '';
  starter = 'custom';
  other = '';
  message = '';
  preview: any;
  loading = false;
  private request = 0;

  ngOnChanges(changes: any) {
    if (changes.target || changes.config || changes.revision) {
      this.newName = this.other = '';
      this.starter = 'custom';
    }
    if (Object.keys(changes).some(key => key !== 'results')) this.reset();
  }

  get rules() { return this.config.checks?.[this.target] || {}; }
  get names() { return Object.keys(this.rules); }
  get tables() {
    return Object.keys(this.config.steps).filter(id => id !== this.target && this.config.steps[id].target_table);
  }

  reset() {
    this.message = '';
    this.preview = null;
    this.loading = false;
    this.request++;
  }

  change() {
    this.reset();
    this.onchange();
  }

  add() {
    const name = this.newName.trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) || name === '__proto__' ||
        this.names.includes(name)) {
      this.message = 'Use a unique name with letters, digits and underscores. Start with a letter or underscore.';
      return;
    }
    const table = this.config.steps[this.target].target_table;
    const compare = this.starter === 'custom' ? '' : this.other;
    const reference = this.config.steps[compare]?.target_table;
    let sql = `SELECT *\nFROM ${table}\nWHERE `;
    if (this.starter === 'value') {
      sql = `WITH comparison AS (
  SELECT
    (SELECT count(*) FROM ${table}) AS actual,
    ${reference ? '(SELECT count(*) FROM ' + reference + ')' : '0'} AS expected
)
SELECT actual, expected, actual - expected AS difference
FROM comparison
WHERE actual IS NULL OR expected IS NULL
   OR actual IS DISTINCT FROM expected`;
    } else if (this.starter === 'rows') {
      if (!reference) { this.message = 'Choose a comparison table.'; return; }
      sql = `WITH extra AS (
  SELECT * FROM ${table}
  EXCEPT ALL SELECT * FROM ${reference}
), missing AS (
  SELECT * FROM ${reference}
  EXCEPT ALL SELECT * FROM ${table}
)
SELECT 'extra' AS issue, * FROM extra
UNION ALL
SELECT 'missing' AS issue, * FROM missing`;
    }
    this.config.checks = { ...this.config.checks, [this.target]: {
      ...this.rules, [name]: { sql, compare_with: compare ? [compare] : [], on_failure: 'warn' },
    }};
    this.newName = this.other = '';
    this.change();
  }

  remove(name: string) {
    if (!confirm(`Remove check ${name}?`)) return;
    delete this.rules[name];
    if (!this.names.length) delete this.config.checks[this.target];
    if (!Object.keys(this.config.checks).length) delete this.config.checks;
    this.change();
  }

  toggle(rule: any, id: string, checked: boolean) {
    const inputs = new Set(rule.compare_with || []);
    if (checked) inputs.add(id);
    else inputs.delete(id);
    rule.compare_with = [...inputs];
    this.change();
  }

  async inspect(name: string) {
    this.reset();
    const request = this.request;
    this.loading = true;
    try {
      const result = await api('/api/checks/preview', 'POST', {
        report_id: this.config.report_id, asset_id: this.target, check_name: name,
        month: this.month, location: this.location, variant: this.variant, revision: this.revision,
      });
      if (request === this.request) this.preview = { name, ...result };
    } catch (error: any) {
      if (request === this.request) this.message = error.message;
    } finally {
      if (request === this.request) this.loading = false;
    }
  }
}
