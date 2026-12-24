"""Estimate issue difficulty and send a report to the authenticated Gmail user."""
import os
import re
import smtplib
import ssl
from email.message import EmailMessage


def difficulty(issue):
    labels = {label['name'].lower().strip() for label in issue.get('labels', [])}
    for level in ('hard', 'medium', 'easy'):
        if labels & {level, f'difficulty: {level}', f'difficulty/{level}', f'difficulty-{level}'}:
            return level.title(), 'Repository difficulty label'
    title = issue['title'].lower()
    if re.search(r'\b(migration|migrate|concurrency|race condition|redesign|distributed|breaking change|deadlock)\b', title):
        return 'Hard', 'Potential compatibility or coordination risk'
    if 'good first issue' in labels:
        return 'Easy', 'Marked as a good first issue'
    if re.search(r'\b(typo|spelling|readme|docs|documentation|broken link)\b', title):
        return 'Easy', 'Appears to be a focused documentation change'
    return 'Medium', 'Scope unclear or requires implementation and regression testing'


def send_report(result, body):
    address = os.getenv('GMAIL_ADDRESS', '')
    password = os.getenv('GMAIL_APP_PASSWORD')
    if not password or not re.fullmatch(r'[a-zA-Z0-9._+-]+@gmail\.com', address, re.I):
        raise ValueError('Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD to email yourself')
    msg = EmailMessage()
    msg['From'] = msg['To'] = address
    msg['Subject'] = f"{result['repository']} | {len(result['issues'])} open issues in this report"
    msg.set_content(body)
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ssl.create_default_context(),
                           timeout=30) as server:
        server.login(address, password)
        server.send_message(msg)
