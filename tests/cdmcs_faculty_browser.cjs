/* Targeted browser check through the dedicated persistent launcher. */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_NODE_MODULE || 'playwright-core');

async function main() {
    const [base, directory, day, evidence] = process.argv.slice(2);
    assert.equal(new URL(base).hostname, '127.0.0.1');
    const manifest = JSON.parse(await fs.readFile(path.join(directory, 'faculty-profile.json'), 'utf8'));
    assert.equal(manifest.kind, 'campus-space-fictional-faculty');
    const credentials = JSON.parse(await fs.readFile(path.join(directory, 'fictional-logins.json'), 'utf8'));
    if (evidence) await fs.mkdir(evidence, { recursive: true });
    const browser = await chromium.launch({ channel: 'msedge', headless: true });
    try {
        const errors = [];
        for (const role of ['Student', 'Instructor', 'TeachingAssistant', 'Staff', 'Administrator']) {
            const context = await browser.newContext();
            const page = await context.newPage();
            page.on('pageerror', error => errors.push(error.name));
            const [, , , , , username] = manifest.roster.find(row => row[2] === role && row[5]);
            await page.goto(base + '/login');
            await page.locator('#username').fill(username);
            await page.locator('#password').fill(credentials[username]);
            await Promise.all([page.waitForNavigation(), page.getByRole('button', { name: 'Sign in' }).click()]);
            assert.notEqual(new URL(page.url()).pathname, '/login');
            if (role === 'Staff' && evidence) assert.equal(new URL(page.url()).pathname, '/meetings/');
            if (new URL(page.url()).pathname !== '/meetings/') {
                await page.locator('a[href="/meetings/"]').first().click();
            }
            assert.equal(new URL(page.url()).pathname, '/meetings/');
            if (role === 'Student') {
                if (evidence) {
                    assert.ok(await page.getByRole('heading', { name: 'Meetings', exact: true }).isVisible());
                    await page.getByRole('main').screenshot({ path: path.join(evidence, '01-meetings.png'), animations: 'disabled' });
                    await page.getByRole('link', { name: 'Schedule a student–professor appointment' }).click();
                    const faculty = page.locator('#faculty');
                    await faculty.selectOption({ index: 1 });
                    await page.locator('details[data-picker="professorIds"] summary').click();
                    await page.locator('input[name="professorIds"]:enabled').first().check();
                    await page.locator('#appointment-date').fill(day);
                    await page.locator('#find-times').click();
                    await page.locator('#times-list button').first().waitFor();
                    assert.match(await page.locator('#times-message').innerText(), /published professor office hours/);
                    await page.locator('#times-list').screenshot({
                        path: path.join(evidence, '02-office-hours-options.png'), animations: 'disabled',
                    });
                }
                await page.goto(base + '/meetings/new');
                const guest = manifest.roster.find(row => row[2] === 'Instructor' && row[5]);
                const choice = page.locator(`input[name="requiredIds"][value="${guest[0]}"]`);
                const picker = choice.locator('xpath=ancestor::details');
                if (await picker.getAttribute('open') === null) await picker.locator('summary').click();
                await choice.check();
                await page.getByLabel('First date').fill(day);
                await page.getByLabel('Last date').fill(day);
                await Promise.all([page.waitForNavigation(), page.getByRole('button', { name: 'Find times' }).click()]);
                assert.ok(await page.getByRole('region', { name: 'Direct options' }).getByRole('radio').count());
                if (evidence) {
                    assert.equal(await page.getByRole('region', { name: 'Options requiring one move' }).count(), 0);
                    await page.setViewportSize({ width: 390, height: 880 });
                    await page.getByRole('region', { name: 'Direct options' }).screenshot({
                        path: path.join(evidence, '03-direct-meeting-options.png'), animations: 'disabled',
                    });
                }
                await page.goto(base + '/meetings/preferences');
                assert.ok(await page.getByRole('heading', { name: 'Meeting availability' }).isVisible());
            }
            await context.close();
        }
        assert.deepEqual(errors, []);
        console.log(evidence ?
            'Five fictional workspaces opened Meetings. Office-hour and direct group options rendered in Edge without page errors.' :
            'Five fictional workspaces opened Group meetings. Native options and availability rendered in Edge.');
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
