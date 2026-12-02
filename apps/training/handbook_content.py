"""Starting text for the in-app Workflow handbook (Help → Handbook).

Each section is shown only to the roles in `audiences`. Admins edit sections in
Settings → Training → Handbook; this file only seeds sections that don't exist yet.

Writing format (kept simple so anyone can edit it):
  - a line starting with "- " is a bullet; indent it 2 spaces to nest it under the line above
  - a line starting with "1. " (any number) is a numbered step
  - "### Heading" is a small heading
  - **words** are bold; a blank line starts a new paragraph
"""

ALL = ["admin", "manager", "recruiter", "event_staff"]
RECRUITING = ["admin", "manager", "recruiter"]
MANAGING = ["admin", "manager"]

HANDBOOK = [
    dict(slug="whos-who", position=10, audiences=ALL, title="Who's who",
         summary="The kinds of accounts in the app and what each one does.",
         guides=["find-your-way-around"],
         body="""- **Admin:** everything, including settings, staff, reminders, sign-up forms and training.
- **Manager:** events, staffing, customers, approvals, positions and recruiting. Can view both portals.
- **Recruiter:** participants, touchpoints, texts and emails, and connecting people to positions. Can view the participant portal.
- **Event staff:** their schedule, asking to work events, and checking in at events.
- **Participant:** a job seeker. Uses the participant portal.
- **Customer:** an employer. Uses the customer portal. Their company lead manages their own team.

This handbook shows you the parts for your role. Step-by-step click-throughs are in Help → Step-by-step guides, and each section links to the ones that match."""),

    dict(slug="working-an-event", position=20, audiences=ALL, title="Working an event",
         summary="Asking to work, your schedule, and checking in on the day.",
         guides=["ask-to-work-an-event", "your-schedule", "check-in-at-an-event"],
         body="""1. **Ask to work it:** events that are open for staff show under My stuff → Schedule. Pick your days and send the request. A manager approves or declines it.
2. **Check your schedule:** My stuff → Schedule shows where to be, arrival times, housing, travel notes and contacts.
3. **Reminder texts:** you get one two days before and the evening before an event you're working, and another if the date, time or place changes.
4. **On the day:** check in for each day you work. Pick your role and whether you drove. Mileage is worked out for you.
5. **At the event:** you can see sign-ups and participants, look up phone numbers and re-send someone's ticket."""),

    dict(slug="your-days-and-pay", position=30, audiences=ALL, title="Your days and pay",
         summary="How your days worked turn into pay.",
         guides=["your-schedule"],
         body="""- Your days worked come from your event check-ins.
- If My pay is turned on for you, My stuff → My pay shows each week's pay stub and your year-to-date totals.
- Missing a day or mileage? Tell your manager before payroll is approved so they can add it.
- You get an email when a new pay statement is ready."""),

    dict(slug="people-coming-in", position=100, audiences=RECRUITING, title="People coming in",
         summary="How job seekers get into the app and become ready to recruit.",
         guides=["add-a-participant", "import-participants", "find-a-participant"],
         body="""**Goal:** every job seeker ends up as one participant record that's ready to recruit.

1. **At an event (most people):** they sign up at the trailer on the event's sign-up form. That records their details, the event, and the terms they agreed to. Results from stations attach to their record.
2. **Online:** they sign up on the website form, which sends it to the app. "How they found us" shows Online.
3. **Added by staff:** Participants → + Add participant, for someone you met another way.
4. **Imports:** admins bring in spreadsheets. Older event sign-ups and the old dashboard were brought in this way. Imported people keep the event they came from, and the consent they gave at that event counts as a completed sign-up.
5. **Duplicates:** the app matches on email and phone and flags possible duplicates so staff can merge them.
6. **Ready to recruit:** a person can be put forward to customers once their sign-up and consent are on record. If something's missing, their recruiting page says what.

**Notifications:** the "New participant" reminder tells chosen staff when someone new comes in. It can be limited, for example to certain events, trades or areas."""),

    dict(slug="participant-journey", position=105, audiences=ALL, title="A participant's journey",
         summary="From finding us to signing up, the emails they get, their account and staying in touch.",
         guides=[],
         body="""[[diagram:participant-journey]]
Pink boxes are sent automatically. Each one is listed, with its on/off switch and wording, in Settings → Automations.

### 1. How they find us
- **Online:** the sign-up form on the website (often from a Facebook or Google ad). If they came from an ad, the app records which one, so Insights can show where people come from.
- **At an event:** they scan the QR code at the trailer and fill in the form on their phone. Some sign up ahead of time from the event's own sign-up page.

### 2. The sign-up form
**Website (4 pages):**
1. **Personal information:** name, date of birth, email, phone, city, state.
2. **Education and employment** (education is required).
3. **Trade interests and experience.**
4. **Career preferences**, then "How would you like to be updated…?" with **Email** and **Text** boxes (optional), and "By submitting, you agree to our Privacy Policy" above Submit. Pressing Submit is their agreement, recorded the same way as the consent page.

**Events, including signing up ahead (5 pages):** the same pages, plus a **Consent** page after personal information with the full policy, the "I agree" box and the optional news-by-email and news-by-text boxes.

Which way the website form works is set on the form's page in the form builder ("Agreement"). Answers save as they go. When they finish, they become a participant in the app (or are matched to their existing record).

### 3. If they stop partway
- **Online, after page 1:** about a day later they get the **finish-your-sign-up email**, just once. Its "Continue my sign-up" link takes them back to where they left off, on any phone or computer, and works one time.
- **If they still don't finish:** nothing more is sent. They aren't a participant yet, and they don't count in reports.
- **Event sign-ups:** they don't get this email. Staff at the trailer can help them finish on the spot.

### 4. Right after they finish
- **Online:** the **thank-you email**: what happens next, their link to set up their account, and our Facebook page.
- **For an event:** their **ticket** right away, by email or text (whichever they picked). If they signed up ahead, they get an **event reminder** the day before at 4 PM with when, where and their ticket link.
- **Possible duplicate:** if they look like someone already in the app, the record waits for staff review ("Sign-ups to review" on Home), and their account link waits until it's sorted out.

### 5. At and after the event
- **Check-in:** their check-in and station results go on their record.
- **After-event email:** at 10 AM the next morning, everyone who checked in gets a thank-you naming the event, with their account link and our Facebook page.
- **Didn't show up:** people who signed up but didn't check in don't get the after-event email.

### 6. Their account (the portal)
- **The set-up link:** comes in the thank-you or after-event email and works for 30 days. They choose a password and they're in.
- **Reminders:** if they haven't set it up, a fresh link goes out on day 3 and day 7.
- **Lost or expired link:** they can ask for a new one on the sign-in page, or staff can re-send it from the person's page.
- **What they can do:** see upcoming events and sign up, see posted jobs and say they're interested, and keep their profile, work history and documents up to date.

### 7. Staying in touch
- **News by email:** people who ticked the box are added to Mailchimp automatically. Unsubscribes come back to the app.
- **News by text:** people who ticked the box are added to the EZ Texting group "Built to Work news". Replying STOP takes them out.
- **Changing their mind:** they can turn email news on or off in their account, unsubscribe from any news email, or reply STOP to a text. Staff can change email news on their page (with a note on how they agreed).
- **One-to-one:** recruiters can always text or email someone from their page, whatever they chose about news. The only exception is a phone that replied STOP, which can't get any text until it replies START.
- **People from before December 2026:** the one-time stay-in-touch email asks them about news and gives them their account link.

### 8. What staff see
- **Participants:** the person, how they found us (event or online, and which ad), their answers and consent.
- **Their page:** recruiting status, messages sent and received, and their news choices.
- **Insights:** they count toward new participants and qualified leads, event versus online, and cost per lead."""),

    dict(slug="working-with-participants", position=110, audiences=RECRUITING, title="Working with participants",
         summary="Finding people, keeping in touch, and keeping their record complete.",
         guides=["read-a-profile", "log-a-touchpoint", "text-or-email-someone", "work-your-inbox", "follow-ups", "upload-a-document"],
         body="""1. **Find them:** Participants, with search and filters (trade interest, event, how they found us, area and more).
2. **Read the profile:** overview, work history, documents, Culture Index, qualifications, job connections and touchpoints.
3. **Log a touchpoint** for every call, text, email or meeting, and set a follow-up date if there's more to do.
4. **Text or email** from the profile. Replies land in the Inbox (Mine / Unassigned). Mark them handled when done. People who reply STOP can't be texted until they reply START.
5. **Follow-ups:** Participants → Follow-ups lists everyone you promised to get back to, soonest first.
6. **Documents:** upload from the profile (Documents → Manage). Anything BTW staff upload is marked verified automatically."""),

    dict(slug="positions-and-hires", position=120, audiences=RECRUITING, title="Positions, recruiting and hires",
         summary="From a customer's job request to a confirmed hire.",
         guides=["add-a-position", "approvals", "connect-a-candidate"],
         body="""**Goal:** fill a customer's job with the right participant, and record the hire.

1. **Position comes in:** the customer requests it in their portal, or staff add it (customer → + New position). The customer can tick "Post this job for Built to Work participants?"
2. **BTW is told:** the customer's BTW recruiter gets the "New position" reminder (or the Recruiting lead if none is set).
3. **Approve:** a manager or admin presses **Approve** or **Send back for changes**. On the approve screen:
  - Pick the fee (skilled, general labor or no charge). The customer's bank is charged.
  - Tick "Post this job for participants" to put it on the participant job board. The screen shows what participants will see. No company name is shown.
4. **Recruiting starts automatically:** approving sets up recruiting, owned by the customer's BTW recruiter, and posts it if chosen. It shows under Recruiting → Positions.
5. **Find candidates:** on the position, press + Add candidate for suggested matches. Participants can also show interest in posted jobs.
6. **Add to position:** review a match → **Add to position**. Nothing is shared with the customer yet.
7. **Work the pipeline:** contact them, log touchpoints, and change the stage as things happen.
8. **Share with customer:** on the candidate, press **Share with customer**. You can preview what the customer sees first. The customer gets an email and sees the candidate in their portal.
9. **Customer updates the status:** the customer runs the interviews and updates the status: Interested → Interview scheduled → Interviewed → Offer made → Hired, or Not a fit at any time, with an optional date and note.
  - BTW's stage follows along automatically and never moves backwards.
  - The recruiter gets a reminder each time, until someone logs a touchpoint.
  - "Not a fit" doesn't close the candidate out. The recruiter decides and changes the stage.
10. **Confirm the hire:** when the customer marks someone Hired, the recruiter checks it and presses **Confirm hire**. Only BTW can make a hire official.
11. **Work history:** the job is added to the participant's work history as "Placed by Built to Work", with the company, position and start date.

**Other reminders:** customer hasn't responded to a shared candidate, and paid-for positions still short on candidates."""),

    dict(slug="participant-side", position=130, audiences=RECRUITING, title="What participants see",
         summary="The participant portal.",
         guides=[],
         body="""- **Home:** their upcoming events, jobs and next steps.
- **Events:** see upcoming events and sign up.
- **Jobs:** see posted jobs and say they're interested. BTW sees the interest on the position.
- **Profile:** update contact details, work history and documents.
- **Help:** participant guides.
- **How they get in:** everyone who signs up gets a link to set up their account. Online sign-ups get it in the thank-you email right away; event sign-ups get it in the after-event email the next morning. Reminders follow on day 3 and day 7. Staff can re-send it from the person's page.

To see it the way they do: Settings → Portals."""),

    dict(slug="customer-side", position=140, audiences=RECRUITING, title="What customers see",
         summary="The customer portal.",
         guides=[],
         body="""- **Dashboard:** candidates waiting on them, open positions, interviews and hires.
- **Positions:** request a new one (with the option to post it for participants), and see its status or changes requested.
- **Candidates:** review who BTW shared and keep the status updated, with a date and note. They can also log touchpoints with BTW.
- **Company & team:** company details and who at their company can use the portal.
- **Billing:** bank setup and charges.
- **Help:** customer guides.

Admins and managers can see it with practice data: Settings → Portals."""),

    dict(slug="running-events", position=200, audiences=MANAGING, title="Running events",
         summary="Create an event, staff it, and close it out.",
         guides=["create-an-event", "staff-an-event", "close-out-an-event"],
         body="""1. **Create:** Events → + New event. Add the date, place, purpose and stations, then fill in staff, schedule, housing and sign-up from its page.
2. **Publish to staff:** staff can then see it and ask to work it.
3. **Staff it:** approve work requests in Approvals, or add people directly, with a role for each day.
4. **Event day:** staff check in from their phone. Participants sign up at the trailer and go through stations.
5. **Close out:** check the staff check-ins (fix missed ones), add expenses, look over the report, then More → Mark complete.

**Notifications:** reminders for upcoming events, staffing gaps and events not closed out. Events marked "Managed outside of this app" (still run in Base44) get no reminders or to-dos."""),

    dict(slug="customers", position=210, audiences=MANAGING, title="Customers, start to finish",
         summary="Onboarding, their BTW recruiter, and portal access.",
         guides=["onboard-a-customer", "customer-portal-access"],
         body="""1. **Start onboarding:** Customers → Onboarding → + Onboard customer. Enter the company name and the contact's email.
2. **Fill it in or send it:** go through the steps yourself (Company, Contacts, Work & hiring, W-9 & agreement), or use ••• → Email the link so the customer fills it in.
3. **Review and create:** when it's submitted, press Review → Create customer.
4. **Pick their BTW recruiter:** on the customer, Edit → Built to Work recruiter. New positions from this customer go to that person, and they run the recruiting. If nobody is picked, the Recruiting lead gets them.
5. **Portal access:** Plan & portal → Send invitation. The contact sets a password. Their company lead can then add their own team.
6. **Ongoing:** notes, touchpoints, positions, campaigns and billing all live on the customer's page."""),

    dict(slug="billing", position=220, audiences=MANAGING, title="Billing",
         summary="Position fees and how customers are charged.",
         guides=["add-a-position"],
         body="""1. **Bank setup:** the customer connects a bank account in their portal (Billing), through Stripe.
2. **Fees are set at approval:** skilled positions are charged in sets of 3 candidates, general labor per person needed, or no charge.
3. **Charging:** if the bank is ready, the charge goes through right after approval. If not, it waits and charges once the bank is added.
4. **Changes:** approving an updated version defaults to no new charge. Pick a fee only if they're adding candidates or people.
5. **Track it:** the customer's Billing tab shows each charge, monthly agreements, and candidates paid for vs delivered. Monthly agreements never renew on their own."""),

    dict(slug="payroll", position=230, audiences=MANAGING, title="Payroll",
         summary="Checking days worked and approving pay.",
         guides=["close-out-an-event"],
         body="""1. Staff days come from event check-ins. Fix missed check-ins when you close out the event.
2. Before the pay week ends, a reminder flags missing workdays or mileage.
3. The payroll approver reviews and approves. A reminder goes out when payroll is ready.
4. Staff get an email when their pay statement is ready."""),

    dict(slug="reminders", position=240, audiences=ALL, title="Reminders and notifications",
         summary="Who hears about what, and how.",
         guides=["reminders-setup"],
         body="""- **The bell and Inbox:** reminders meant for you show in the bell and your Inbox.
- **Your choices:** under My stuff you can choose how you hear about things (email, text, bell or reminder) where that's allowed.
- **Who gets what:** each reminder goes to a role (like Recruiting lead), to the person tied to the item (like the recruiter on a position), or to named people. If nobody is set, admins get it.
- **Going forward only:** turning a reminder on doesn't send alerts for old items.
- **Admins:** Settings → Reminders lists every reminder. Change the timing, who gets it and how, or add your own."""),

    dict(slug="admin-setup", position=300, audiences=["admin"], title="Admin and setup",
         summary="Staff, forms, training and connections.",
         guides=["add-staff", "sign-up-forms", "training-setup", "reminders-setup"],
         body="""- **Staff:** Settings → Staff → Add staff. Choose Create a sign-in, tick their roles (Manager, Recruiter, Event staff) and any reminder roles they cover, and email them a link to set their own password.
- **Sign-up forms:** edit the event and online sign-up forms. Changes go live when published.
- **Training and this handbook:** Settings → Training. Edit guides, add videos, and edit handbook sections and who sees each one.
- **Sign-in messages:** Settings → Sign-in messages, a pop-up shown on next sign-in, by account type.
- **Email signatures:** each person sets theirs. The company logo is added automatically.
- **Connections:** Stripe (billing), Mailchimp (marketing), email and text. Keys are entered on the app's Connections page, never shared in chat.
- **Automations:** Settings → Automations has the thank-you, after-event and stay-in-touch emails, the news lists and other automatic messages."""),
]

HANDBOOK += [
    dict(slug="automatic-emails", position=305, audiences=["admin"], title="Emails and texts people get from us",
         summary="Thank-you emails, account links, news lists and one-to-one messages.",
         guides=[],
         body="""- **Where:** Settings → Automations lists everything the app sends on its own, whether it's on, and links to change it. App sign-ins stay in Settings → Connections.
- **After an online sign-up:** the thank-you email goes right away, with their link to set up their account and our Facebook page. Edit it and turn it on in Settings → Automations → Thank-you email (also from the sign-up form page).
- **Didn't finish the online form:** about a day after someone stops partway (after giving their name and email), they get one email with a link back to where they left off. Settings → Automations → Finish-your-sign-up email.
- **The day before an event:** everyone signed up gets a reminder with when, where and their ticket link, by email or text (the way they chose for their ticket). Settings → Automations → Event reminder the day before.
- **After an event:** at 10 AM the next morning, everyone who checked in gets a thank-you email naming the event, with their account link. Settings → Automations → After-event email. It's never sent more than 3 days late.
- **Account reminders:** if they haven't set up their account, a reminder goes on day 3 and day 7 after the link was sent.
- **News by email:** people who said yes are kept in Mailchimp automatically. Write and send news emails in Mailchimp.
- **News by text:** people who said yes are kept in the EZ Texting group "Built to Work news". Write and send the text in EZ Texting to that group.
- **Stay-in-touch email:** a one-time email asking past participants if they want news. Settings → Automations → Stay-in-touch email. Each address is asked once; it can be sent again later to people added since.
- **One-to-one texts and emails:** recruiters can always text or email someone from their page, whatever they chose about news. The only block is a phone that replied STOP, until it replies START."""),
]


# ------------------------------------------------------------------ Customers (shown in the customer portal's Help)
HANDBOOK += [
    dict(slug="customer-how-it-works", position=400, audiences=["customer"], title="How working with Built to Work goes",
         summary="From asking for workers to a confirmed hire.",
         guides=["customer-getting-started"],
         body="""1. **You tell us what you need:** request a position in the portal.
2. **We review it:** we check the details with you, confirm the fee, and approve it. Then we start recruiting.
3. **We find and check candidates:** we look through people in our program, talk with them, and check their skills and experience.
4. **We share candidates with you:** you get an email, and they show up under Candidates. You only see what each person agreed to share.
5. **You interview and decide:** you run the interviews. Keep each candidate's status updated so we can help along the way.
6. **You hire:** mark them Hired. We confirm it with you, and it becomes official."""),

    dict(slug="customer-positions", position=410, audiences=["customer"], title="Requesting a position",
         summary="What to include and what happens next.",
         guides=["customer-request-position"],
         body="""1. Press **+ Request a position** on your dashboard or the Positions page.
2. Fill in each section: the role, where the work is, pay and benefits, schedule, skills and experience, and who we should talk to. You can save a draft and finish later.
3. **Posting it for participants (optional):** in the last section, tick "Post this job for Built to Work participants?" A short version of the job is shown to people in our program so they can say they're interested. Your company name and private details aren't shown.
4. Submit it. It shows under Positions as "Waiting on Built to Work" until we approve it, or we send it back with questions.
5. Need a change later? Edit the position and submit the update. We review changes the same way."""),

    dict(slug="customer-candidates", position=420, audiences=["customer"], title="Reviewing candidates and keeping us updated",
         summary="Your part once we share someone with you.",
         guides=["customer-review-candidates"],
         body="""1. Open **Candidates**. "Waiting on you" lists people who need your answer.
2. Open a candidate to see their summary, work history, certifications, results and any documents they agreed to share.
3. **Update the status** as things move:
  - **Interested:** you'd like to talk to them.
  - **Interview scheduled:** add the interview date.
  - **Interviewed**
  - **Offer made**
  - **Hired:** add the start date.
  - **Not a fit:** at any time. A short note on why helps us send better candidates.
4. Add a note any time, or just send a note without changing the status.
5. We're told every time you update a candidate, so we can follow up with them."""),

    dict(slug="customer-hiring", position=430, audiences=["customer"], title="When you hire someone",
         summary="What happens after you mark someone Hired.",
         guides=[],
         body="""- Mark the candidate **Hired** and add their start date.
- Built to Work confirms the hire with you. Until then it shows as "Hired · waiting on Built to Work".
- Once it's confirmed, it's recorded as an official hire, and we stay in touch with the new hire to help them get off to a good start."""),

    dict(slug="customer-billing", position=440, audiences=["customer"], title="Fees and billing",
         summary="How positions are charged.",
         guides=[],
         body="""- **Bank account:** connect your company's bank account under Billing. It's handled securely through Stripe.
- **When you're charged:** after we approve a position. Skilled positions are charged in sets of 3 candidates; general labor is charged per person needed. We confirm the fee with you first.
- **Changes:** updating a position doesn't add a new charge unless you're asking for more candidates or people.
- **Your records:** Billing shows each charge and its status, and candidates paid for vs delivered."""),

    dict(slug="customer-team-access", position=450, audiences=["customer"], title="Your team's access",
         summary="Who at your company can use the portal.",
         guides=["customer-team"],
         body="""- **Company & team** shows who can use the portal and how many seats you have.
- Your company lead can invite coworkers. They get an email to set up their own sign-in.
- The lead can choose who can request and edit positions, and who can respond to candidates.
- Someone leaves? Pause or remove their access there."""),
]

# ------------------------------------------------------------------ Participants (shown in the participant portal's Help)
HANDBOOK += [
    dict(slug="participant-how-it-works", position=500, audiences=["participant"], title="How Built to Work helps you find work",
         summary="What we do and what to expect.",
         guides=["participant-getting-started"],
         body="""1. **You sign up:** at one of our events or online.
2. **You show us what you can do:** at events you can try hands-on stations, and your results are saved to your account.
3. **You tell us what you're looking for:** keep your profile up to date with your skills, experience and the work you want.
4. **We match you with jobs:** we work with employers who are hiring. When a job fits you, a Built to Work recruiter reaches out.
5. **We introduce you to the employer:** with your OK, we share your information with them.
6. **You interview and get hired:** the employer interviews you and makes the decision. We're with you along the way."""),

    dict(slug="participant-events", position=510, audiences=["participant"], title="Events",
         summary="Signing up and what happens at the trailer.",
         guides=["participant-sign-up-for-an-event"],
         body="""- **Find one:** Events lists what's coming up near you.
- **Sign up:** open an event and press Confirm registration. Your ticket is under My activity.
- **At the event:** check in with your ticket, then try the stations. They show your skills, and your results are saved to your account.
- **Can't make it?** No problem. Sign up for another one when it suits you."""),

    dict(slug="participant-jobs-overview", position=520, audiences=["participant"], title="Jobs",
         summary="Seeing open jobs and showing interest.",
         guides=["participant-jobs"],
         body="""- **Jobs** lists open jobs from employers we work with. Search by trade or location.
- If one fits, say you're interested. A Built to Work recruiter reviews it and gets in touch.
- **My interests** shows the jobs you've asked about.
- We may also reach out about jobs you haven't seen yet, based on your profile."""),

    dict(slug="participant-put-forward", position=530, audiences=["participant"], title="When we put you forward for a job",
         summary="What happens when an employer is interested.",
         guides=[],
         body="""1. A Built to Work recruiter talks with you about the job first.
2. With your OK, we share your information with the employer. You agreed to what can be shared when you signed up.
3. The employer reviews it and may ask to interview you. We help you get ready.
4. If you're hired, the job is added to your work history with Built to Work."""),

    dict(slug="participant-profile", position=540, audiences=["participant"], title="Keeping your profile up to date",
         summary="Why it matters and what to update.",
         guides=["participant-update-profile"],
         body="""- **Contact details:** so we can reach you about jobs and events.
- **Work history and skills:** the more we know, the better we can match you.
- **The work you want:** trades, locations, and when you can start.
- **Documents:** add your resume, licenses or certificates.

**Questions?** Reply to any text or email from Built to Work and someone on our team will help."""),
]

HANDBOOK += [
    dict(slug="insights", position=235, audiences=MANAGING, title="Insights: what's working",
         summary="Lead sources and cost, hiring speed, the job market, and who we reach.",
         guides=[],
         body="""Reports & Analytics → **Insights** has four views. Pick a date range at the top.

- **Lead sources & cost:** events vs online (and Facebook vs Google), with how many people became qualified, were shared with employers and were hired, plus cost per person, per qualified lead and per hire. Each event is listed too.
- **Hiring speed:** average days to fill a position, candidates shared per hire, touchpoints per hire, how fast customers reply, and where candidates drop off.
- **Job market:** average pay by trade, job types, shifts, and the skills and certifications employers ask for. **Shareable version** opens a clean page with no company names to print or send to schools and partners.
- **Who we reach:** qualified rates by age, current situation and source, with a note when data is thin.

### Keeping it accurate
1. **What counts as qualified:** Settings → Insights. Tick the conditions, press "See how many would qualify", then Save. All Insights numbers use it.
2. **Ad spend:** Insights → Ad spend. Upload the export from Facebook Ads Manager or Google Ads, or add spend by hand. Uploads can be undone.
3. **Ad tags:** online sign-ups are matched to Facebook or Google when the ad link carries the tags (utm_source and so on). Without them they show as "Online, source not tagged".
4. **Event costs** come from each event's report, so close out events to keep them complete.

Groups under 10 people are marked "small group". Read those with care."""),
]
