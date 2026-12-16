"""Fictional contract wording for the merge benchmark. Every party, figure and clause is invented.

Slots: {A} and {B} are the parties, {S} is what the agreement is about, and
{n1} {n2} {m1} {p1} are day, month and percentage figures chosen per clause.
"""

TOPICS = {
    "Commencement and term": [
        "This agreement takes effect on the Effective Date and continues for an initial term of {m1} months, unless it is ended earlier in accordance with its terms.",
        "At the end of the initial term this agreement renews automatically for successive periods of twelve (12) months, unless either party gives at least {n1} days’ written notice that it does not wish to renew.",
        "{A} may propose changes to the terms that will apply during a renewal period by giving notice to {B} no later than {n2} days before that period begins.",
        "If the parties continue to perform after expiry without signing a renewal, the terms of this agreement continue to apply on a month-to-month basis until either party ends the arrangement by written notice.",
        "The expiry of this agreement does not affect any order, statement of work or commitment that is expressed to continue beyond the date of expiry.",
    ],
    "Scope": [
        "{A} shall provide {S} to {B} with reasonable skill and care and in accordance with the specifications set out in the schedules.",
        "{B} acknowledges that the specifications describe the whole of what {A} has agreed to provide, and that anything further must be agreed through the change procedure.",
        "{A} may make minor alterations to the way in which {S} is provided if the alteration does not materially reduce quality, and shall tell {B} about the alteration within {n1} days.",
        "Where the specifications are silent or ambiguous, {A} shall apply the standard that a competent provider of the same kind would apply in similar circumstances.",
        "Nothing in this agreement obliges {B} to purchase any minimum volume, and {A} confirms that it has not relied on any forecast supplied by {B}.",
        "{A} shall assign a named lead to the relationship and shall not replace that person without first consulting {B}, except in the case of illness or resignation.",
    ],
    "Price and payment": [
        "{B} shall pay the charges set out in the schedules within {n1} days after the date on which it receives a valid and undisputed invoice.",
        "All charges are stated exclusive of value added tax, which {B} shall pay in addition at the rate that applies on the date of the invoice.",
        "If {B} fails to pay an undisputed amount by its due date, {A} may charge interest on the overdue amount at {p1} per cent a year above the base rate of the central bank, accruing daily until payment.",
        "{B} may withhold payment of any part of an invoice that it disputes in good faith, provided that it explains the dispute in writing within {n2} days and pays the undisputed part on time.",
        "{A} may increase the charges once in each calendar year by a percentage that does not exceed the published rise in consumer prices over the preceding twelve months.",
        "Neither party may set off any sum owed under this agreement against any sum owed under another agreement unless the other party has agreed to the set-off in writing.",
    ],
    "Expenses": [
        "{B} shall reimburse travel, accommodation and subsistence expenses that are reasonably and properly incurred, approved in advance and supported by receipts.",
        "Expenses claimed more than {n1} days after they were incurred are not payable unless {B} agrees otherwise.",
        "Travel shall be booked in standard class, and any single journey that costs more than five hundred pounds requires the prior written approval of {B}.",
    ],
    "Confidential information": [
        "Each party shall keep the other party’s Confidential Information secret and shall not use it for any purpose other than performing its obligations or exercising its rights under this agreement.",
        "A party may disclose Confidential Information to those of its employees, officers, advisers and subcontractors who need to know it, provided that they are bound by duties of confidence no less strict than those in this clause.",
        "The duties in this clause do not apply to information that is or becomes public other than through a breach, was already lawfully known to the recipient, or was developed independently without reference to the discloser’s information.",
        "If a party is required by law or by a regulator to disclose Confidential Information, it shall, so far as the law permits, give the other party at least {n1} days’ notice before making the disclosure.",
        "The duties in this clause continue for {m1} months after the end of this agreement, and for as long as the information remains a trade secret.",
        "On request, the recipient shall return or destroy all Confidential Information within {n2} days and confirm in writing that it has done so.",
    ],
    "Data protection": [
        "Each party shall comply with the data protection laws that apply to it, and nothing in this agreement relieves either party of its own duties under those laws.",
        "Where {A} processes personal data on behalf of {B}, it shall do so only on the documented instructions of {B} and only for as long as is necessary to provide {S}.",
        "{A} shall notify {B} without undue delay, and in any event within seventy-two (72) hours, after becoming aware of a personal data breach that affects the data of {B}.",
        "{A} shall not engage another processor without giving {B} at least {n1} days’ prior written notice and an opportunity to object on reasonable grounds.",
        "{A} shall make available to {B} all information that is necessary to demonstrate compliance with this clause, and shall allow for audits on reasonable notice no more than once in each year.",
        "Personal data shall not be transferred outside the territory unless appropriate safeguards are in place and {B} has given its prior written consent.",
    ],
    "Intellectual property": [
        "Each party keeps ownership of all intellectual property rights that it owned before the Effective Date or that it develops independently of this agreement.",
        "Rights in the deliverables pass to {B} on payment in full of the charges that relate to them, and {A} shall sign any document that is reasonably needed to give effect to that transfer.",
        "{A} grants {B} a non-exclusive, perpetual and royalty-free licence to use any pre-existing material that is incorporated into the deliverables, to the extent needed to use the deliverables.",
        "{A} shall ensure that every individual who contributes to the deliverables waives any moral rights that the individual may have in them.",
        "Neither party may use the other party’s name, logo or trade marks in any publicity without prior written consent, which shall not be unreasonably withheld.",
    ],
    "Third-party claims": [
        "{A} shall indemnify {B} against all losses arising from a claim that the use of the deliverables in accordance with this agreement infringes the intellectual property rights of a third party.",
        "{B} shall notify {A} of any such claim within {n1} days after becoming aware of it, and shall not admit liability or agree a settlement without the prior written consent of {A}.",
        "{A} may take over the conduct of the claim at its own cost, in which case {B} shall provide such help as {A} reasonably requests.",
        "If an infringement is found or appears likely, {A} shall at its own expense either obtain the right for {B} to continue using the item, or replace or modify the item so that it no longer infringes.",
        "The indemnity does not apply to the extent that the claim results from a modification made by {B} or from use in combination with items that {A} did not supply or approve.",
    ],
    "Warranties": [
        "Each party warrants that it has full power and authority to enter into this agreement and that doing so does not breach any other obligation by which it is bound.",
        "{A} warrants that {S} will conform in all material respects to the specifications for a period of {n1} days after delivery.",
        "If {B} notifies {A} of a breach of warranty within the warranty period, {A} shall correct the fault at no additional charge within {n2} days.",
        "{A} warrants that it holds, and will maintain throughout the term, all licences and consents that are needed to perform its obligations.",
        "Except as set out in this agreement, all warranties and conditions that might otherwise be implied by statute or common law are excluded to the fullest extent that the law allows.",
    ],
    "Limitation of liability": [
        "Nothing in this agreement limits or excludes liability for death or personal injury caused by negligence, for fraud, or for anything else for which liability cannot lawfully be limited.",
        "Subject to the first paragraph of this clause, neither party is liable for any loss of profit, loss of business or indirect or consequential loss.",
        "Subject to the first paragraph of this clause, the total liability of each party in any contract year shall not exceed {p2} per cent of the charges paid or payable in that year.",
        "The limit in this clause does not apply to the obligation of {B} to pay the charges, nor to either party’s liability under the indemnities.",
        "Each party shall take reasonable steps to mitigate any loss for which it seeks to recover from the other.",
        "A claim may not be brought under this agreement more than {m1} months after the date on which the claimant first became aware, or ought reasonably to have become aware, of the circumstances giving rise to it.",
    ],
    "Insurance": [
        "{A} shall maintain professional indemnity insurance of at least two million pounds for each claim, and public liability insurance of at least five million pounds for each event.",
        "The policies shall be held with a reputable insurer throughout the term and for {m1} months afterwards.",
        "{A} shall provide evidence of cover within {n1} days after a written request, and shall notify {B} promptly if any policy is cancelled, not renewed or materially changed.",
        "The terms of any insurance, or the amount of cover, do not limit the liability of {A} under this agreement.",
    ],
    "Termination": [
        "Either party may end this agreement for convenience by giving the other at least {n2} days’ written notice, but not so as to expire before the first anniversary of the Effective Date.",
        "Either party may end this agreement immediately by written notice if the other commits a material breach that cannot be remedied, or that it fails to remedy within {n1} days after being asked in writing to do so.",
        "Either party may end this agreement immediately by written notice if the other becomes insolvent, enters administration, makes an arrangement with its creditors or ceases to carry on business.",
        "{A} may suspend performance if an undisputed invoice remains unpaid for more than {n2} days, provided that it has first given {B} a written warning.",
        "{B} may end this agreement immediately by written notice if there is a change of control of {A} to which {B} has not consented.",
        "The right to end this agreement is in addition to any other right or remedy that a party may have.",
    ],
    "Consequences of termination": [
        "On termination {B} shall pay all charges for {S} provided up to the date of termination, and {A} shall refund any charges paid in advance for the period after that date.",
        "Each party shall within {n1} days return all equipment, materials and documents that belong to the other.",
        "{A} shall provide reasonable help to transfer {S} to {B} or to a replacement provider for a period of up to {m2} months, at its then current rates.",
        "Any provision that is expressed or intended to continue after termination remains in full force and effect.",
    ],
    "Events outside a party’s control": [
        "Neither party is in breach of this agreement, or liable for delay in performing it, if the delay or failure results from events beyond its reasonable control.",
        "The affected party shall notify the other within {n1} days after the start of the event, describe its likely effect and use reasonable endeavours to limit that effect.",
        "If the event continues for more than {n2} days, the party that is not affected may end this agreement by giving fourteen (14) days’ written notice.",
        "A shortage of staff, a failure of a subcontractor or a lack of funds is not by itself an event beyond a party’s reasonable control.",
    ],
    "Assignment and subcontracting": [
        "Neither party may assign, transfer, charge or otherwise deal with its rights under this agreement without the prior written consent of the other, which shall not be unreasonably withheld or delayed.",
        "{A} may subcontract the performance of its obligations only with the prior written consent of {B}, and remains responsible for everything its subcontractors do or fail to do.",
        "Either party may assign this agreement to a member of its group if it gives the other party at least {n1} days’ written notice and remains liable for the performance of the assignee.",
        "A change of control of a party is not an assignment for the purposes of this clause.",
    ],
    "Compliance": [
        "Each party shall comply with all laws relating to bribery and corruption, and shall maintain policies and procedures that are designed to prevent its staff from committing any offence under those laws.",
        "{A} shall take reasonable steps to ensure that slavery and human trafficking do not take place in its business or in any part of its supply chain.",
        "{A} shall keep complete and accurate records that demonstrate compliance with this clause for at least six (6) years and shall make them available on request.",
        "A breach of this clause is a material breach that cannot be remedied.",
        "Each party shall report to the other any request for an undue financial advantage received in connection with this agreement within {n1} days after receiving it.",
    ],
    "Records and audit": [
        "{A} shall keep full and accurate records of the time spent, the materials used and the charges made in connection with {S}.",
        "{B} or its auditors may inspect the records on giving at least {n1} days’ written notice, during normal working hours and no more than twice in any year.",
        "If an audit shows that {B} has been overcharged by more than {p1} per cent in any period, {A} shall repay the excess together with the reasonable cost of the audit.",
        "The auditors shall comply with the reasonable security and confidentiality requirements that {A} notifies to them in advance.",
    ],
    "Governance": [
        "Each party shall appoint a representative who has authority to make decisions about the day-to-day operation of this agreement.",
        "The representatives shall meet at least once in each month to review performance, open issues and forthcoming work.",
        "{A} shall circulate a written report at least {n3} days before each meeting, covering performance against the service levels, incidents, risks and proposed changes.",
        "Decisions recorded in the minutes of a meeting do not change this agreement unless they are set out in a written variation signed by both parties.",
    ],
    "Change procedure": [
        "Either party may propose a change by sending the other a written request that describes the change and the reasons for it.",
        "{A} shall respond within {n1} days with a written estimate of the effect of the change on the charges, the timetable and the specifications.",
        "Neither party is obliged to agree to a change, but neither party shall unreasonably refuse or delay its agreement to a change that is required by law.",
        "Until a change is agreed in writing, the parties shall continue to perform this agreement as if the change had not been proposed.",
    ],
    "Disputes": [
        "If a dispute arises, the representatives of the parties shall meet within {n3} days after a written request and attempt in good faith to resolve it.",
        "If the representatives cannot resolve the dispute within {n1} days, it shall be referred to a director of each party, who shall meet within a further fourteen (14) days.",
        "If the dispute is not resolved by the directors, either party may refer it to mediation under the rules of a recognised mediation body, and the parties shall share the mediator’s fees equally.",
        "Nothing in this clause prevents a party from applying to the court at any time for an urgent injunction or other interim relief.",
    ],
    "Notices": [
        "A notice under this agreement must be in writing and delivered by hand, by recorded post or by email to the address stated for the recipient at the head of this agreement.",
        "A notice is treated as received on delivery if delivered by hand, on the second working day after posting if sent by recorded post, and at nine o’clock on the next working day if sent by email.",
        "A party may change its address for notices by giving the other at least {n3} days’ written notice.",
        "This clause does not apply to the service of documents in legal proceedings.",
    ],
    "General": [
        "This agreement contains the whole agreement between the parties about its subject matter and replaces all earlier drafts, agreements and understandings.",
        "No variation of this agreement is effective unless it is in writing and signed by an authorised representative of each party.",
        "A failure or delay by a party in exercising a right does not waive that right, and a partial exercise does not prevent any further exercise.",
        "If any provision is found to be invalid or unenforceable, the remaining provisions continue in force and the parties shall agree a valid replacement that comes closest to the original intention.",
        "Nothing in this agreement creates a partnership or a relationship of employer and employee between the parties, or makes either party the agent of the other.",
        "A person who is not a party to this agreement has no right to enforce any of its terms.",
        "This agreement may be signed in any number of counterparts, each of which is an original and all of which together make one agreement.",
    ],
    "Governing law": [
        "This agreement, and any dispute or non-contractual obligation arising out of it, is governed by the laws of England and Wales.",
        "The courts of England and Wales have exclusive jurisdiction to settle any dispute arising out of this agreement.",
    ],
    "Staff": [
        "{A} shall ensure that all staff who work on {S} are suitably qualified, experienced and trained, and have passed appropriate background checks.",
        "While on the premises of {B}, the staff of {A} shall comply with all health, safety and security rules that are notified to them.",
        "{B} may, on reasonable grounds and by written notice, require {A} to remove any individual from the work within {n3} days.",
        "Neither party shall, during the term and for {m2} months afterwards, employ or engage any member of the other’s staff who has worked on this agreement, except through a public advertisement.",
        "{A} remains solely responsible for the pay, tax and benefits of its staff and shall indemnify {B} against any claim that they are employed by {B}.",
    ],
    "Business continuity": [
        "{A} shall maintain a business continuity plan that is designed to restore {S} within forty-eight (48) hours after an interruption.",
        "{A} shall test the plan at least once in each year and shall give {B} a summary of the results within {n1} days after the test.",
        "If a test shows a material weakness, {A} shall correct it promptly and repeat the relevant part of the test.",
    ],
    "Security": [
        "{A} shall maintain appropriate technical and organisational measures to protect the information of {B} against unauthorised access, loss and alteration.",
        "Access to the systems of {B} is limited to named individuals who need it, and {A} shall remove access within one (1) working day after it is no longer needed.",
        "{A} shall commission an independent penetration test at least once in each year and shall correct any serious weakness within {n1} days.",
        "{A} shall keep access logs for at least {m2} months and shall provide them to {B} on request.",
    ],
    "Inspection and acceptance": [
        "{B} shall inspect each delivery within {n3} days after receiving it and shall notify {A} in writing of any shortage or visible defect.",
        "If {B} does not give notice within that period, the delivery is treated as accepted, except for a defect that could not have been found by reasonable inspection.",
        "{A} shall at its own cost repair or replace any item that is validly rejected within {n1} days after the notice of rejection.",
        "If a replacement item is also validly rejected, {B} may cancel the order in whole or in part and recover any amount already paid for it.",
    ],
    "Title and risk": [
        "Risk in each item passes to {B} on completion of delivery at the agreed location.",
        "Title to each item does not pass to {B} until {A} has received payment in full for that item.",
        "Until title passes, {B} shall store the item separately, keep it insured for its full price and not remove any identifying mark.",
    ],
    "Conditions": [
        "The obligations of the parties under this agreement are conditional on each of the conditions set out in the schedules being satisfied or waived in writing.",
        "Each party shall use reasonable endeavours to satisfy the conditions for which it is responsible as soon as practicable and in any event within {n2} days.",
        "If any condition is not satisfied or waived by the long stop date, either party may end this agreement by written notice without liability to the other.",
        "A party that becomes aware of anything that may prevent a condition from being satisfied shall tell the other within {n3} days.",
    ],
    "Reserved matters": [
        "The parties shall ensure that none of the matters listed in the schedules is carried out without the prior written approval of holders of at least {p3} per cent of the voting rights.",
        "A request for approval shall be answered within {n1} days, and a holder who does not answer within that period is treated as having refused.",
        "An approval may be given for a single transaction or for a class of transactions, and may be subject to conditions.",
    ],
    "Transfer of interests": [
        "A holder who wishes to transfer any interest shall first offer it to the other holders in proportion to their existing holdings by a written notice that states the price.",
        "The other holders may accept the offer, in whole or in part, within {n1} days after receiving the notice.",
        "Any interest that is not taken up may be sold to a third party within {n2} days, at a price no lower than the price stated in the notice.",
        "A holder may transfer an interest to a member of its own group without making an offer, provided that the recipient agrees in writing to be bound by this agreement.",
    ],
    "Repair and alterations": [
        "{B} shall keep the interior in good and substantial repair and condition and shall decorate it at least once in every {m3} years.",
        "{B} shall not make any structural alteration, and shall not make any other alteration without the prior written consent of {A}.",
        "{A} may enter on giving at least {n3} days’ written notice, or without notice in an emergency, to inspect the condition and to carry out repairs.",
        "At the end of the term {B} shall remove its fixtures and make good any damage caused by their removal.",
    ],
    "Drawdown and repayment": [
        "{B} may draw the facility in one or more amounts by giving at least {n3} days’ written notice, provided that no event of default has occurred.",
        "Interest accrues daily on the amount outstanding at {p1} per cent a year above the reference rate and is payable at the end of each quarter.",
        "{B} shall repay the facility in equal quarterly instalments, the first of which falls due {m2} months after the first drawing.",
        "{B} may repay all or part of the facility early, without penalty, by giving at least {n1} days’ written notice.",
        "Amounts that are repaid may not be drawn again.",
    ],
    "Financial undertakings": [
        "{B} shall ensure that the ratio of net debt to adjusted earnings does not exceed three and a half to one on any test date.",
        "{B} shall deliver audited annual accounts within {m4} days after the end of each financial year, together with a certificate of compliance signed by two directors.",
        "{B} shall not create any security over its assets, or dispose of any material asset, without the prior written consent of {A}.",
        "{B} shall notify {A} of any event of default within {n3} days after becoming aware of it.",
    ],
}

# Sentences for the numbered schedules that make the long agreements long. {i} is the item, {item} its name.
SCHEDULE_SENTENCES = [
    "This part sets out the requirements that apply to {item} and is to be read together with the main body of this agreement.",
    "{A} shall complete the initial set-up of {item} within {n2} days after the Effective Date and shall confirm completion in writing.",
    "Requests that relate to {item} shall be logged on the day on which they are received and given a unique reference.",
    "{A} shall acknowledge an urgent request about {item} within {h1} hours and shall provide a progress update at least every {h2} hours until it is closed.",
    "Planned maintenance that affects {item} shall be carried out outside normal working hours, on at least {n3} days’ prior notice.",
    "The target availability for {item} is {p9} per cent, measured over each calendar month and excluding planned maintenance.",
    "If the target for {item} is missed in {w1} consecutive months, {B} may require {A} to produce a written improvement plan within {n3} days.",
    "{B} shall provide the information, access and decisions that {A} reasonably needs in order to deliver {item} in accordance with the timetable.",
    "The charges for {item} are fixed for the first {m2} months and are payable in equal monthly instalments in arrears.",
    "Any document produced in the course of delivering {item} shall be supplied in an editable electronic format and retained for {m1} months.",
    "The representatives shall review the performance of {item} in each quarter and record any agreed action in the minutes.",
    "On termination, {A} shall hand over all current records that relate to {item} within {n1} days and in a commonly used format.",
]
ITEMS = ["service desk support", "network monitoring", "desktop management", "application hosting", "database administration", "payroll processing",
         "invoice handling", "document storage", "warehouse operations", "vehicle maintenance", "site cleaning", "catering at head office",
         "security guarding", "reception cover", "recruitment administration", "training records", "customer correspondence", "complaints handling",
         "regulatory reporting", "asset tracking", "software testing", "release management", "identity management", "mail room operations",
         "energy monitoring", "waste collection", "fire safety checks", "lift maintenance", "print services", "expenses processing",
         "supplier onboarding", "contract archiving", "telephone systems", "video conferencing", "mobile devices", "backup and recovery",
         "data migration", "management reporting", "market research", "translation services", "quality inspection", "returns processing",
         "spare parts", "equipment calibration", "laboratory supplies", "packaging", "export documentation", "customs clearance",
         "project accounting", "treasury operations"]

NEW_CLAUSES = [
    "{A} shall appoint an independent adviser, at its own cost, to review the arrangements described in this clause once in every two years.",
    "The parties shall publish a joint summary of their performance under this clause on the anniversary of the Effective Date.",
    "{B} may ask for a written explanation of any decision taken under this clause, and {A} shall provide it within {n3} days.",
    "For the purposes of this clause, a working day does not include any day on which banks in the City of London are closed.",
    "The rights in this clause may be exercised by any successor in title, provided that the successor has given notice of its interest.",
    "{A} shall hold any money received under this clause on trust for {B} in a separate and clearly designated account.",
    "Where this clause requires a document to be signed, an electronic signature from a recognised provider is sufficient.",
    "{B} shall not be required to disclose any advice that is subject to legal privilege in order to comply with this clause.",
    "Any estimate given under this clause is made in good faith, but it does not bind the party that gives it.",
    "The parties shall review the operation of this clause jointly within six months after any change in the applicable law.",
    "{A} shall bear the reasonable legal costs that {B} incurs in considering a request made under this clause.",
    "A dispute about this clause shall be decided by an expert, whose decision is final except in the case of obvious error.",
]
NEW_FOOTNOTES = ["Figure to be confirmed by the finance team before signature.", "Wording follows the position agreed on the call of 3 March.",
                 "Subject to tax advice that has been requested but not yet received.", "Cross-check against the side letter before completion."]
COMMENTS = ["Are we comfortable with this?", "Agreed.", "Please check with the client.", "This is off market. Can we push back?",
            "Our standard position is shorter than this.", "Agreed.", "Does this still work after the last call?", "Needs a defined term.",
            "Flag for the partner.", "Insurers will want to see this.", "Not sure this is enforceable. Please confirm.", "Agreed.",
            "Is this the number the client signed off?", "Please align with the other schedule."]
REPLIES = ["Yes, confirmed with the client today.", "Leave it for now and raise it on the call.", "Agreed.", "Changed back, see the email of Tuesday."]

# (words in the agreement, two different things people change them to)
SWAPS = [
    ("reasonable endeavours", "all reasonable endeavours", "best endeavours"), ("prior written consent", "prior written approval", "express written consent"),
    ("without undue delay", "immediately", "as soon as reasonably practicable"), ("in writing", "in writing or by email", "by signed letter"),
    ("material breach", "serious breach", "material or persistent breach"), ("written notice", "written notice by recorded post", "formal written notice"),
    ("at its own cost", "at the cost of the party in default", "at its sole cost and risk"), ("promptly", "within two working days", "without delay"),
    ("in good faith", "honestly and in good faith", "acting reasonably"), ("reasonable skill and care", "the highest professional standards", "due skill, care and diligence"),
    ("shall not", "must not", "may not"), ("full and accurate records", "complete records", "detailed and auditable records"),
    ("normal working hours", "the hours of nine to five on a working day", "office hours"), ("reputable insurer", "insurer of good standing", "insurer rated A or better"),
    ("all losses", "all direct losses", "all losses, damages, costs and expenses"), ("on request", "within five days after a request", "promptly on request"),
    ("at least once in each year", "at least twice in each year", "every six months"), ("agreed in writing", "agreed in a signed document", "agreed by exchange of emails"),
    ("calendar month", "quarter", "period of four weeks"), ("unique reference", "reference number", "unique ticket number"),
    ("minutes", "written minutes", "action log"), ("reasonably needs", "asks for", "reasonably requires"),
    ("equal monthly instalments", "equal quarterly instalments", "monthly instalments"), ("a commonly used format", "an open format", "a format chosen by the recipient"),
    ("outside normal", "entirely outside normal", "where possible outside normal"), ("the parties", "both parties", "the parties jointly"),
]
PROVISOS = [", save where the delay is caused by the other party", ", unless the parties agree otherwise at the time", ", in each case acting reasonably",
            ", and shall keep a written record of having done so", ", subject always to the limits in this agreement"]
