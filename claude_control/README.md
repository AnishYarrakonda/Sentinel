# Claude control

One web page where our team sees what each of our three Claudes is doing, asks one to pause, sets which job comes first, and answers questions.

**Tested on pretend data, not in Google yet.** Written by Claude. See `docs/ai-code-log.md`.

![The page on a laptop, with pretend data](pictures/1280-light.png)

## How it works

The page is a screen for a Google Sheet. That is all it is.

1. You press a button. The page writes a row in the sheet. It says **Saved**.
2. Later, a Claude reads the sheet and writes its name and the time in that row. The page says **Seen by**.
3. When the Claude has finished, it writes that too. The page says **Done**.

The page never says "Paused" because you pressed Pause. It says "Pause asked, not seen yet" until that Claude has written that it paused.

| File | What it is |
|---|---|
| `Code.gs` | Runs in Google. Reads and writes the sheet. |
| `index.html` | The page people see. |
| `appsscript.json` | What the program may do (two small permissions), and who may open the web page. |

## What it can't do

- **It can't reach into a Claude.** Each Claude sees an order the next time it reads the sheet, and that can take hours. To stop a Claude at once, open that Claude and press stop.
- It never controls a drone, fan, servo or motor, and has no button for one.
- Nothing in it approves a flight, a fan test, a safety switch, the Phase 0 page, a payment, an email, sharing, deleting or a plan change.
- Any Claude can write in the sheet, so a row isn't proof that a person said it. The page doesn't check who you say you are.
- It can't look up how much of a Claude limit is used. It shows what someone typed, and when.

## Try it without Google (safe, nothing is real)

Download `index.html` and open it in a browser. It says DEMO and uses pretend data. The black bar at the top has two extra buttons: one acts like the Claudes reading the sheet, and one makes the next save fail so you can see the error.

## Put it in Google (about 10 minutes, a person does this)

There are two ways to open the page. They use the same files and the same sheet.

- **From a menu in the sheet.** Set this up first. Google's guide says it can open the sheet it's attached to. It's for a computer, not a phone.
- **As a web page with its own link.** This would work on a phone too, but it probably won't be able to open the sheet. Try it second.

**Before step 7, Vedhanth has to say yes to the two permissions listed there.** Use a computer.

1. In your own Drive (not in the Sentinel folder yet), make a new Google Sheet and name it `CLAUDE CONTROL`.
2. In the sheet, choose **Extensions**, then **Apps Script**. A new tab opens. Name the project `Claude control`.
3. Press the gear (**Project Settings**) and turn on **Show "appsscript.json" manifest file in editor**. Go back to the editor (**< >**).
4. Open `appsscript.json`, delete what is there, and paste our `appsscript.json`.
5. Open `Code.gs`, delete what is there, and paste our `Code.gs`.
6. Press **+** next to Files, choose **HTML**, and name it `index` (Google adds `.html`). Delete what is there and paste our `index.html`. Press save.
7. At the top, choose the function `setup` and press **Run**. Google asks for permission. Exactly two are fine, and Google may word them a little differently:
   - the spreadsheet this program is attached to (`spreadsheets.currentonly`)
   - showing a window inside the sheet (`script.container.ui`)

   **If it asks for anything more, such as all your spreadsheets, Drive or email, press Cancel and stop.** Google may also warn that it hasn't checked this app. That is normal for a program you pasted in yourself.
8. Look at the sheet. It now has the tabs Claudes, Orders, Jobs and Questions.

**The menu way:**

9. Load the sheet again. After a few seconds there is a new menu, **Claude control**, next to Help. Choose **Open**.
10. Press **Pause** on one card and wait for "Saved in the sheet". Close the window and look at the Orders tab. It has a new row. Open the page again and press **Take back the pause**.

If the page can't read the sheet, try a browser window where you are signed in to only one Google account.

**The web page, as a try:**

11. In Apps Script, press **Deploy**, then **New deployment**. Press the gear and choose **Web app**. Set **Execute as** to **User accessing the web app** and **Who has access** to **Only myself**. Press **Deploy** and open the link.
12. If the page says it can't reach its sheet, that's what we expect. Use the menu, and turn the web page off (below). Don't give it a bigger permission.

**When Vedhanth says the others may use it:**

13. Move the sheet into the Sentinel folder. From then on, everyone who can edit files in that folder can edit the sheet and the program in it, and sees the menu too. Each person gives their own permission the first time. "Only myself" in step 11 is only about the web page.

Keep the links out of this repo. It is public.

**Why the web page might fail:** [Google's guide](https://developers.google.com/apps-script/guides/bound) says a web page can't use the call that opens "the sheet I'm attached to". Other ways to open it need permission to all your sheets, and we don't want that. The call is in one place, `openSheet_` in `Code.gs`.

**To put in a newer version:** paste the new files and save. The menu uses them right away. For the web page, also choose **Deploy**, **Manage deployments**, the pencil, **Version: New version**, **Deploy**. Its link stays the same.

## Turn it off

1. **The menu:** in Apps Script, open `Code.gs`, delete everything in it and save. The menu is gone the next time the sheet loads. The sheet and its rows stay.
2. **The web page:** in Apps Script choose **Deploy**, **Manage deployments**, the deployment, **Archive**. The link stops working.
3. To take the permission away too, open <https://myaccount.google.com/connections>, find `Claude control` and remove it.

## The sheet

Times are Pacific and look like `1 Jan 2027, 3:05 PM`. Without the year, the page can't read a time and says so. It never guesses.

- **Claudes:** each Claude writes its own State (`Working`, `Waiting` or `Paused`), Doing now, Link (starts with `https://`) and Last report. After 2 hours without a report the page says "No news since".
- **Orders:** people write these through the page. An order for all three is three rows. A Claude writes only "Seen by, time" (such as `Anish's Claude, 1 Jan 2027, 3:05 PM`), "Result" and "Done, time", in its own rows. If Result starts with `Taken back by`, a person took the order back, so don't do it.
- **Jobs:** which TD number comes first and whose Claude does it. INCOMPLETE TASKS is still the real task list.
- **Questions:** a Claude adds a row with a new ID. A person answers through the page.

The program finds rows by ID and columns by heading, so sorting the sheet is fine. `setup` can be run again at any time. It adds missing tabs and headings and never erases a row.

## Tests

```bash
node --test tests/claude_control/code_test.js     # the real Code.gs on a pretend sheet. GitHub runs these too
node tests/claude_control/page_check.js           # the real page in a real browser. Needs Playwright
```
