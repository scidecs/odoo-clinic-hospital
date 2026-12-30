# Clinic & Hospital Manager

Patients, appointments, visits, pharmacy, lab, beds and billing in one app. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
Published by [Scidecs](https://www.scidecs.com).

It keeps records and prepares invoices. It gives no medical advice and is not a medical device.

## What it does

| Area | Main steps |
|---|---|
| Reception | Register patients (possible duplicates are shown), find free times, book, give queue tokens, waiting room screen without names |
| Visits | Vital signs, complaint, history, examination, diagnosis, plan, notes; the doctor signs the visit |
| Prescriptions | Written and signed by the doctor, printed with allergies and registration number |
| Pharmacy | Hand out batches that expire first, refuse expired ones, part hand-outs, sales without prescription, take back. Every hand-out is an Odoo stock transfer |
| Laboratory | Own tests, units and reference ranges by sex and age; sample, results, approval, printed report, corrected reports |
| Beds | Wards, bed board, admission, moves, progress notes, discharge summary, charge per night |
| Billing | Fees, medicines, tests and bed days become one draft Odoo invoice per patient |

Pharmacy, laboratory and beds can each be switched off in the settings.

## Set-up

1. Install the app. It brings in Invoicing and Inventory with expiry dates. Choose your country package in Invoicing if you have none.
2. *Settings > Clinic*: time zone, pharmacy stock location, invoice style.
3. *Settings > Users*: give each person a role (table below). Whoever installs the app gets all roles for the set-up.
   **Take the medical roles off that user again before you go live.**
4. *Clinic > Configuration > Doctors*: working hours, fees, days off and the Odoo user who signs for the doctor.
5. *Pharmacy > Medicines*: mark products as medicines and receive batches with expiry dates in Inventory.
6. *Laboratory > Lab Tests*: enter your tests with your own reference ranges. None are supplied.
7. *Configuration > Diagnosis List*: import the list you use with the normal Odoo import, or let doctors type the diagnosis.
8. Set the right tax on the four service products (consultation, lab test, bed day, other service).

To try it with made-up patients, install it on a test database with demo data.

## Who sees what

| Role | Sees and does |
|---|---|
| Reception | Patient contact details, appointments, queue, bed board. No medical fields |
| Nurse | The above plus visits, vital signs, notes, prescriptions, lab results, admissions |
| Doctor | Everything a nurse sees; writes, signs and discharges |
| Pharmacy | Prescriptions (only signed ones can be handed out), allergies, hand-outs and stock of medicines |
| Laboratory | Lab orders, samples, results and approval, allergies |
| Billing | Charges and patient invoices. No medical fields |
| Clinic Administrator | Doctors, wards, lists and the access log. No medical records |

A signed visit or prescription, an approved lab report and a discharge can't be changed or deleted. Corrections are added as
dated notes or, in the lab, as a new report that names the one it replaces.

## Limits of version 1.0

- No checks of allergies, interactions or doses, and no other clinical decision support.
- No claim of compliance with any health or privacy law. Check what your country asks for, including hosting and backups.
- The access log covers records opened on their form, changed, signed, cancelled or printed. It does not list reads through lists,
  exports, the Odoo API or the database. System administrators can always give themselves access.
- All doctors and nurses of a company see all patients of that company.
- A contact is created with a patient's first invoice, and Contacts are visible to all internal users. Accounting users see the lines
  of invoices; choose *One line per kind of service* to keep names of medicines and tests off them.
- Stock users see medicines and the dispense number, not the patient.
- Visits opened without an appointment are not charged automatically: add the charge by hand.
- Medicines are taken back as a whole hand-out. A discharge can't be reopened.
- No ICD or SNOMED CT codes, reference ranges or medicine list are supplied.
- Not included: insurance, government health networks, FHIR, devices, telemedicine, operating theatre, intensive care, blood bank,
  patient portal, SMS or WhatsApp reminders.
- Tested with automated tests on Odoo 17, 18, 19 and 20 Community and by hand on Odoo 19 with made-up data. Not tested on Enterprise and
  not yet used in a real clinic.

## Usage reporting and update alerts

The app sends nothing until an administrator allows it. After an install or upgrade from Apps, an administrator is asked once:
*Allow* or *No thanks*. Leaving the page counts as no. The answer can be changed in *Clinic > Updates & Alerts*.

If allowed, the app sends Scidecs a short report once a day and shows new versions and critical fixes on that screen. The report contains
an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts for this app and an alert contact if you entered one.
Never patients, medical records, appointments, prescriptions, results, doctors or amounts. Scidecs may look up public information about your company to understand who uses its apps.
Privacy policy: https://www.scidecs.com/privacy

Each administrator gets one to-do per new version, removed after the upgrade.

## Help

hello@scidecs.com, WhatsApp +91 80951 95951, www.scidecs.com/contact
