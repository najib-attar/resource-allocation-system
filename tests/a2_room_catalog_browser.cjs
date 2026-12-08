/* Room directory to independent request on an owned fictional profile. */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_NODE_MODULE || 'playwright-core');

async function main() {
    const [base, directory, day, evidence] = process.argv.slice(2);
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
        await page.goto(base + '/rooms/directory?date=' + day);
        await page.getByLabel('Room category').selectOption('Classroom');
        await page.getByRole('checkbox', { name: 'Projector' }).check();
        await page.getByRole('button', { name: 'Filter rooms' }).click();
        const room = page.getByRole('region', {name: 'Matching rooms'}).getByRole('link').first();
        await room.waitFor();
        await page.screenshot({ path: path.join(evidence, '01-directory.png') });
        await room.click();
        assert.ok(await page.getByRole('heading', { name: 'Facilities' }).isVisible());
        assert.ok(await page.getByRole('heading', { name: 'Busy intervals' }).isVisible());
        await page.screenshot({ path: path.join(evidence, '02-details.png') });
        await page.getByRole('link', { name: 'Request this room' }).click();
        await page.getByLabel('Purpose', { exact: true }).fill('A2 fictional individual study');
        await page.getByLabel('Total attendees').fill('1');
        await page.getByRole('button', { name: 'Refresh rooms' }).click();
        await page.locator('#room-candidates button').first().waitFor();
        await page.locator('#room-candidates').screenshot({ path: path.join(evidence, '03-request.png') });
        await page.getByRole('button', { name: 'Submit for faculty approval' }).click();
        assert.match(new URL(page.url()).pathname, /^\/rooms\/\d+$/);
        assert.deepEqual(errors, []);
        console.log('Room filtering, dated details, selected room and independent submission passed in Edge.');
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
