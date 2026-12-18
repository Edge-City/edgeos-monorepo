---
name: waivers
description: Turn on waivers, edit and publish the waiver text, see who has signed, send reminders, open signed PDFs, and run the iPad kiosk at the door.
triggers: smartwaiver,import waivers,imported waivers,waiver,waivers,sign waiver,signed waiver,unsigned,who signed,waiver reminder,remind to sign,waiver template,publish waiver,waiver kiosk,kiosk,ipad,release form,liability,waiver pdf,void waiver,exencion,renuncia
routes: /waivers,/waivers/template,/waivers/imported,/waiver-kiosk,/popups/$id/edit
roles: viewer
---
**Where:** Sidebar → "Registrations" → "Waivers" ([Waivers](/waivers)). Text and publishing: "Template" tab ([Template](/waivers/template)). Door iPad: "Waiver Kiosk" ([Waiver Kiosk](/waiver-kiosk)).

**Requires:** A selected gathering with waivers turned on. Admins turn them on with "Turn on waivers" on the Waivers page, or with the "Collect waivers" switch in [Gatherings](/popups) → edit → "Features".

**See who signed:**
1. Open Waivers. Each attendee shows Signed, Missing, Outdated, Imported or Needs staff review, and whether a waiver is required.
2. Use "Search by name or email...", the status, requirement, category and minor filters, and "Export CSV". Outdated means the person needs to sign again. "Needs staff review" means a signature is on file but its seal can't be verified: it doesn't count as cleared, no reminder is offered, and the person can't re-sign until an admin voids that signature (⋮ → "Signatures" → "Void", with a reason) or the sealing key is restored.
3. Operators and above: ⋮ → "Signatures" opens the history, with details and the PDF ("View PDF" / "Download PDF"). Admins can "Void" a signature with a reason.

**Send reminders (operator and above):** ⋮ → "Send reminder" for one person, or "Remind everyone missing". People reminded in the last 24 hours are skipped.

**Edit the text (admin):**
1. Open the Template tab and edit the title, introduction, clauses, closing, notices and acknowledgments. Use "Save draft".
2. "Publish" makes a new version. Choose "Keep existing signatures" or "Everyone signs again". If someone else changed the draft meanwhile, reload it before publishing; "Everyone signs again" does nothing when the draft is unchanged.
3. Published versions can't be edited. They are listed under "Versions".
4. "Pending counsel review" marks the waiver until a lawyer approves it.

**Import SmartWaiver history (admin):** open the "Imported" tab ([Imported](/waivers/imported)), upload the participant CSV and the original PDFs (or a ZIP), then review each record: "Confirm match", "Match manually" or "Reject". Matching only says whose record it is. After downloading and checking the original PDF, "Approve coverage" makes the record count for entry. It is not a new signature. If the record or the waiver version changes while the approval dialog is open, the approval is refused with "This record changed while you were reviewing. Review it again."

**Kiosk (check-in controller and above):** open [Waiver Kiosk](/waiver-kiosk). Staff sign in with an email code, choose the gathering and set a 6 to 12 digit PIN; starting the kiosk signs that browser out of the backoffice, and the kiosk keeps only a device token in memory, never a staff sign-in. Leaving the page and coming back always starts at staff sign-in. Search a name or enter a ticket code, then "Hand to attendee" (kids, minors and anyone whose age is not known need an in-person staff check and go to a parent or guardian). After signing or cancelling, the screen asks "Staff: enter PIN to continue". If a signature request can't be confirmed (timeout, network, or the screen was blanked while it ran) the kiosk says "We couldn't confirm the signature. Staff: check this person's status." and staff check the roster. It also locks after two idle minutes. "Lock kiosk" ends the session.

**Gotchas:**
- Waivers warn at the door, they don't block entry.
- Viewers can see the roster and template but not signatures or PDFs.
