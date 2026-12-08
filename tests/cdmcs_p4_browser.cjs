/* Browser acceptance against a separately provisioned faculty profile. */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_NODE_MODULE || 'playwright-core');

async function main() {
    const [base, directory, day, output, replacementDate, channel = 'msedge'] = process.argv.slice(2);
    const purpose = `${replacementDate ? 'P5' : 'P4'} browser flexible meeting ${day}`;
    assert.equal(new URL(base).hostname, '127.0.0.1');
    assert.ok(path.basename(directory).startsWith(replacementDate ? 'p5-' : 'p4-'));
    const { roster } = JSON.parse(await fs.readFile(path.join(directory, 'faculty-profile.json'), 'utf8'));
    const passwords = JSON.parse(await fs.readFile(path.join(directory, 'fictional-logins.json'), 'utf8'));
    const students = roster.filter(row => row[2] === 'Student' && row[5]);
    const [student, guest, invitee] = students;
    const browser = await chromium.launch({ channel, headless: true });
    const errors = [];

    async function login(person) {
        const page = await browser.newPage({ viewport: { width: 1380, height: 900 } });
        page.on('pageerror', error => errors.push(error.name));
        await page.goto(base + '/login');
        await page.locator('#username').fill(person[5]);
        await page.locator('#password').fill(passwords[person[5]]);
        await click(page, page.getByRole('button', { name: 'Sign in' }));
        assert.notEqual(new URL(page.url()).pathname, '/login');
        return page;
    }

    async function click(page, button) {
        const [response] = await Promise.all([page.waitForNavigation(), button.click()]);
        assert.equal(response.status(), 200);
    }

    async function choose(page, field, person) {
        const choice = page.locator(`input[name="${field}"][value="${person[0]}"]`);
        const details = choice.locator('xpath=ancestor::details');
        if (await details.getAttribute('open') === null) await details.locator('summary').press('Enter');
        await choice.press('Space');
        assert.ok(await choice.isChecked());
        return choice;
    }

    async function search(page) {
        await page.getByLabel('First date').fill(day);
        await page.getByLabel('Last date').fill(day);
        await click(page, page.getByRole('button', { name: 'Find times', exact: true }));
    }

    async function capture(page, filename) {
        assert.notEqual(new URL(page.url()).pathname, '/login');
        await page.screenshot({ path: path.join(output, filename), animations: 'disabled', fullPage: true });
    }

    async function verifyRelocation(organizer, required, original) {
        const arrangementTime = page => page.getByRole('region', { name: 'Arrangement' }).locator('p').first().innerText();
        await organizer.goto(original);
        const previous = await arrangementTime(organizer);
        async function propose(label) {
            await organizer.goto(base + '/meetings/new');
            await choose(organizer, 'requiredIds', guest);
            await organizer.locator('input[name="considerMoves"]').check();
            await search(organizer);
            const options = organizer.getByRole('region', { name: 'Options requiring one move' });
            await options.getByRole('radio').first().check();
            await options.getByLabel('Purpose').fill(`P5 browser ${label} move ${day}`);
            await click(organizer, options.getByRole('button', { name: 'Request meeting' }));
            return organizer.url();
        }

        const refused = await propose('refused');
        await required.goto(refused);
        await click(required, required.getByRole('button', { name: 'Refuse relocation' }));
        assert.match(await required.getByRole('main').innerText(), /original meeting remains in place/);
        await organizer.goto(original);
        assert.equal(await arrangementTime(organizer), previous);

        const accepted = await propose('consented');
        await click(organizer, organizer.getByRole('button', { name: 'Consent to replacement' }));
        await required.goto(accepted);
        await click(required, required.getByRole('button', { name: 'Approve revision' }));
        assert.match(await required.getByRole('main').innerText(), /1 of 2 affected people consented/);
        await capture(required, '06-relocation-awaiting-consent.png');
        await organizer.goto(original);
        assert.equal(await arrangementTime(organizer), previous);
        await click(required, required.getByRole('button', { name: 'Consent to replacement' }));
        await organizer.goto(original);
        assert.notEqual(await arrangementTime(organizer), previous);
        await required.goto(base + '/calendar/?view=day&date=' + day);
        assert.ok(await required.locator(`a[href="${new URL(accepted).pathname}"]`).count());
        await required.goto(base + '/notifications/');
        assert.ok(await required.locator(`a[href="${new URL(accepted).pathname}"]`).count());
    }

    async function verifyPhysicalReplacement(organizer, required) {
        await organizer.goto(base + '/meetings/');
        await click(organizer, organizer.getByRole('link', { name: 'P3 fictional integration physical', exact: true }).first());
        const originalRoom = await organizer.getByRole('link', { name: 'Open room booking' }).getAttribute('href');
        await click(organizer, organizer.getByRole('link', { name: 'Rescheduling and replacement approvals' }));
        const arrangement = page => page.getByRole('region', { name: 'Current meeting' }).locator('p').first().innerText();
        const before = await arrangement(organizer);
        const reschedule = organizer.url();
        await organizer.getByLabel('First date').fill(replacementDate);
        await organizer.getByLabel('Last date').fill(replacementDate);
        await click(organizer, organizer.getByRole('button', { name: 'Find replacement times' }));
        const options = organizer.getByRole('region', { name: 'Room and time options' });
        await options.getByRole('radio').first().check();
        await click(organizer, options.getByRole('button', { name: 'Request replacement room approval' }));
        assert.equal(await arrangement(organizer), before);
        assert.match(await organizer.getByRole('main').innerText(), /Wait for faculty approval/);
        const booking = await organizer.getByRole('link', { name: 'Replacement room request' }).getAttribute('href');

        const staff = await login(roster.find(row => row[2] === 'Staff' && row[5]));
        await staff.goto(base + booking);
        await click(staff, staff.getByRole('button', { name: 'Recheck and approve' }));
        await organizer.goto(base + booking);
        await click(organizer, organizer.getByRole('link', { name: 'Continue rescheduling the group meeting' }));
        await click(organizer, organizer.getByRole('button', { name: 'Find replacement times' }));
        const replacement = organizer.getByRole('region', { name: 'Replacement options' });
        await replacement.getByRole('radio').first().check();
        await click(organizer, replacement.getByRole('button', { name: 'Propose replacement' }));
        assert.equal(await arrangement(organizer), before);
        await required.goto(reschedule);
        await click(required, required.getByRole('button', { name: 'Approve replacement' }));
        assert.notEqual(await arrangement(required), before);
        assert.match(await required.getByRole('region', { name: 'Rescheduling history' }).innerText(), /Applied/);
        await capture(required, '07-physical-replacement-confirmed.png');
        await organizer.goto(base + originalRoom);
        assert.match(await organizer.getByRole('main').innerText(), /Cancelled/);
    }

    try {
        await fs.mkdir(output, { recursive: true });
        const page = await login(student);
        await page.goto(base + '/meetings/new');
        assert.equal(await page.locator('input[name="requiredIds"]').count(), 219);
        const name = page.getByRole('searchbox', { name: 'Find a participant' });
        const role = page.getByLabel('Role', { exact: true });
        const org = page.getByLabel('Organization', { exact: true });
        await name.fill('no matching fictional identity');
        assert.equal(await page.locator('[data-filter-status]').textContent(), '0 matching people.');
        await name.fill(guest[1]);
        await role.selectOption('Student');
        await org.selectOption(guest[4]);
        assert.equal(await page.locator('[data-filter-status]').textContent(), '1 matching person.');
        await choose(page, 'requiredIds', guest);
        assert.ok(await page.locator(`input[name="optionalIds"][value="${guest[0]}"]`).isDisabled());
        await page.locator('fieldset').filter({ has: page.getByRole('searchbox') })
            .screenshot({ path: path.join(output, '01-participant-picker.png'), animations: 'disabled' });
        await name.fill('');
        await role.selectOption('');
        await org.selectOption('');
        for (const person of students.slice(2, 8)) await choose(page, 'requiredIds', person);
        assert.match(await page.locator('[data-participant-status]').textContent(), /^8 of 8/);
        assert.ok(await page.locator(`input[name="requiredIds"][value="${students[8][0]}"]`).isDisabled());
        for (const person of students.slice(2, 8)) {
            await page.getByRole('button', { name: `Remove ${person[1]} from Required guests`, exact: true }).press('Enter');
        }
        assert.ok(await name.evaluate(el => el === document.activeElement));
        await choose(page, 'optionalIds', invitee);
        await search(page);
        const direct = page.getByRole('region', { name: 'Direct options' });
        assert.match(await direct.textContent(), /preferred-time coverage.*modeled cost/s);
        for (const width of [768, 320, 390]) {
            await page.setViewportSize({ width, height: 880 });
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Width ${width}`);
        }
        await direct.getByRole('heading').evaluate(element => element.scrollIntoView({ block: 'start' }));
        await page.screenshot({ path: path.join(output, '02-direct-mobile.png'), animations: 'disabled' });
        await direct.getByRole('radio').first().check();
        await direct.getByLabel('Purpose').fill(purpose);
        await direct.getByRole('checkbox', { name: /considered for a move/ }).check();
        await click(page, direct.getByRole('button', { name: 'Request meeting' }));
        const meeting = page.url();

        const required = await login(guest);
        await required.goto(base + '/meetings/');
        await click(required, required.getByRole('link', { name: `Review meeting request · ${purpose}`, exact: true }));
        await click(required, required.getByRole('button', { name: 'Approve revision' }));
        const optional = await login(invitee);
        await optional.goto(base + '/meetings/');
        assert.ok((await optional.locator('.service-row h3').first().boundingBox()).width > 180);
        await capture(optional, '03-pending-invitation.png');
        await click(optional, optional.getByRole('link', { name: `Respond to invitation · ${purpose}`, exact: true }));
        assert.equal(optional.url(), meeting);
        assert.ok(await optional.getByRole('button', { name: 'Accept invitation' }).isVisible());

        await page.setViewportSize({ width: 1380, height: 900 });
        await page.goto(base + '/meetings/new');
        await choose(page, 'requiredIds', guest);
        await page.locator('input[name="considerMoves"]').check();
        await search(page);
        const conditional = page.getByRole('region', { name: 'Options requiring one move' });
        assert.match(await conditional.textContent(), /Current flexible meeting.*Proposed replacement/s);
        await conditional.screenshot({ path: path.join(output, '04-conditional-options.png'), animations: 'disabled' });

        if (replacementDate) {
            await verifyRelocation(page, required, meeting);
            await verifyPhysicalReplacement(page, required);
        }
        await page.goto(base + '/meetings/');
        await click(page, page.getByRole('link', { name: 'P3 fictional integration physical', exact: true }).first());
        await click(page, page.getByRole('link', { name: 'Rescheduling and replacement approvals' }));
        assert.match(await page.getByRole('main').textContent(), /Rescheduling history.*Applied/s);
        await capture(page, '05-physical-replacement.png');
        for (const roleName of ['Instructor', 'TeachingAssistant', 'Staff', 'Administrator']) {
            const other = await login(roster.find(row => row[2] === roleName && row[5]));
            await click(other, other.locator('a[href="/meetings/"]:visible').first());
            assert.ok(await other.getByRole('heading', { name: 'Needs your response' }).isVisible());
            assert.equal((await other.goto(meeting)).status(), 403);
            assert.ok(!(await other.getByRole('main').innerText()).includes(purpose));
            await other.goto(base + '/meetings/');
            await click(other, other.getByRole('link', { name: 'Availability and preferences', exact: true }));
            assert.ok(await other.getByRole('heading', { name: 'Meeting availability' }).isVisible());
        }
        assert.deepEqual(errors, []);
        if (replacementDate) {
            const result = { browser: channel, version: browser.version(), passed: true, viewportWidths: [320, 390, 768, 1380],
                roles: 5, pageErrors: errors.length, relocationRefusedAndConfirmed: true, physicalReplacementApplied: true };
            await fs.writeFile(path.join(output, 'summary.json'), JSON.stringify(result, null, 2) + '\n');
            console.log(`P5 ${channel} journey passed for picker, invitations, refusal and consent, physical replacement, five roles, keyboard and responsive layout.`);
        } else {
            console.log('P4 Edge acceptance passed for filtering, keyboard controls, 390px layout, invitations, direct and conditional results, replacement navigation and five workspace roles.');
        }
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
