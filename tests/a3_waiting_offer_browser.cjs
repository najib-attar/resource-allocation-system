/* Authenticate and accept one real equipment offer in the separately owned A3 profile. */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_NODE_MODULE || 'playwright-core');

async function main() {
    const [base, directory, , evidence, entry] = process.argv.slice(2);
    assert.equal(new URL(base).hostname, '127.0.0.1');
    const profile = JSON.parse(await fs.readFile(path.join(directory, 'faculty-profile.json'), 'utf8'));
    assert.equal(profile.kind, 'campus-space-fictional-faculty');
    const credentials = JSON.parse(await fs.readFile(path.join(directory, 'fictional-logins.json'), 'utf8'));
    const username = profile.roster.find(row => row[2] === 'Student' && row[5])[5];
    await fs.mkdir(evidence, { recursive: true });
    const browser = await chromium.launch({ channel: 'msedge', headless: true });
    try {
        const page = await browser.newPage({ viewport: { width: 1250, height: 900 } });
        const errors = [];
        page.on('pageerror', error => errors.push(error.name));
        await page.goto(base + '/login');
        await page.locator('#username').fill(username);
        await page.locator('#password').fill(credentials[username]);
        await page.getByRole('button', { name: 'Sign in' }).click();
        await page.goto(base + '/notifications/');
        const inboxOffer = page.locator(`.notification-inbox .notification-item a[href="/waiting-lists/${entry}"]`)
            .filter({ hasText: 'Offer: Fictional electronics kit' });
        assert.match(await inboxOffer.getAttribute('href'), new RegExp('/waiting-lists/' + entry + '$'));
        await inboxOffer.screenshot({ path: path.join(evidence, '02-inbox-notification.png') });
        await inboxOffer.click();
        const offer = page.getByRole('region', { name: 'Reservation offer' });
        await offer.getByText('Confirmation deadline', { exact: false }).waitFor();
        await page.screenshot({ path: path.join(evidence, '01-waiting-offer.png') });
        await offer.getByRole('button', { name: 'Accept offer' }).click();
        const outcome = page.getByRole('link', { name: 'Open assigned reservation' });
        await outcome.waitFor();
        await page.screenshot({ path: path.join(evidence, '03-confirmation-outcome.png') });
        await outcome.click();
        assert.match(new URL(page.url()).pathname, /^\/equipment\/\d+$/);
        await page.locator('.service-status').getByText('Approved', { exact: true }).waitFor();
        assert.deepEqual(errors, []);
        console.log('Inbox offer, deadline, explicit acceptance and approved equipment request passed in Edge.');
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
