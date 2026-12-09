/* Desktop and mobile walkthrough of the owned fictional student portal. */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_NODE_MODULE || 'playwright-core');

async function main() {
    const [base, directory, , evidence, offer, loan] = process.argv.slice(2);
    assert.equal(new URL(base).hostname, '127.0.0.1');
    const profile = JSON.parse(await fs.readFile(path.join(directory, 'faculty-profile.json'), 'utf8'));
    assert.equal(profile.kind, 'campus-space-fictional-faculty');
    const logins = JSON.parse(await fs.readFile(path.join(directory, 'fictional-logins.json'), 'utf8'));
    const username = profile.roster.find(row => row[2] === 'Student' && row[5])[5];
    await fs.mkdir(evidence, { recursive: true });
    const browser = await chromium.launch({ channel: 'msedge', headless: true });
    const errors = [];

    async function signIn(page) {
        page.on('pageerror', error => errors.push(error.name));
        await page.goto(base + '/login');
        await page.locator('#username').fill(username);
        await page.locator('#password').fill(logins[username]);
        await page.getByRole('button', { name: 'Sign in' }).click();
        await page.getByRole('heading', { name: 'Requires your attention' }).waitFor();
    }

    try {
        const desktop = await browser.newPage({ viewport: { width: 1380, height: 1000 } });
        await signIn(desktop);
        const attention = desktop.getByRole('region', { name: 'Requires your attention' });
        await attention.locator(`a[href="/equipment/${loan}"]`).filter({ hasText: 'Return overdue equipment' }).waitFor();
        await attention.locator(`a[href="/waiting-lists/${offer}"]`).filter({ hasText: 'Confirm or decline offer' }).waitFor();
        await attention.getByText('Confirm by', { exact: false }).first().waitFor();
        await desktop.screenshot({ path: path.join(evidence, '01-student-home.png'), fullPage: true });
        await attention.screenshot({ path: path.join(evidence, '02-required-actions.png') });
        await desktop.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: 'My Activity' }).click();
        await desktop.getByLabel('Activity type').selectOption('equipment');
        await desktop.getByLabel('Status').selectOption('action');
        await desktop.getByRole('button', { name: 'Apply filters' }).click();
        assert.match(new URL(desktop.url()).search, /kind=equipment/);
        await desktop.getByText('Partially Returned', { exact: true }).first().waitFor();
        await desktop.screenshot({ path: path.join(evidence, '03-activity-filters.png'), fullPage: true });
        await desktop.locator(`a[href="/equipment/${loan}"]`).filter({ hasText: 'Return overdue equipment' }).click();
        await desktop.getByRole('link', { name: 'Report issue / Give feedback' }).click();
        await desktop.getByLabel('Description').fill('The audio input on the fictional recorder cut out during use.');
        await desktop.getByLabel('Category').selectOption('problem');
        await desktop.screenshot({ path: path.join(evidence, '04-report-issue.png'), fullPage: true });
        await desktop.getByRole('button', { name: 'Submit private report' }).click();
        await desktop.getByText('Your report was sent to the responsible staff.').waitFor();
        assert.equal(await desktop.getByText('Responsible staff review').count(), 0);
        await desktop.screenshot({ path: path.join(evidence, '05-report-receipt.png'), fullPage: true });

        const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
        await signIn(mobile);
        assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await mobile.screenshot({ path: path.join(evidence, '06-student-home-mobile.png'), fullPage: true });
        const mobileNav = mobile.getByRole('navigation', { name: 'Main navigation' });
        await mobileNav.getByRole('link', { name: 'My Activity' }).click();
        await mobile.getByLabel('Activity type').selectOption('waiting');
        await mobile.getByRole('button', { name: 'Apply filters' }).click();
        await mobile.getByText('Offered', { exact: true }).first().waitFor();
        assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await mobile.screenshot({ path: path.join(evidence, '07-activity-mobile.png'), fullPage: true });
        assert.deepEqual(errors, []);
        console.log('A4 authenticated Edge walkthrough passed at 1380px and 390px.');
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
