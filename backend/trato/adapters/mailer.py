"""SesMailer: Amazon SES through the runtime's boto3 (no bundling). Sending real mail needs a verified SES
sender, and outside the SES sandbox AWS approval: both are human steps before deploy."""

from __future__ import annotations

from typing import Any

import boto3

from trato.ports import Mail


class SesMailer:
    def __init__(self, sender: str, client: Any = None) -> None:
        self.sender = sender
        self.ses = client or boto3.client("sesv2")

    def send(self, mail: Mail) -> None:
        self.ses.send_email(
            FromEmailAddress=self.sender,
            Destination={"ToAddresses": [mail.to]},
            Content={
                "Simple": {
                    "Subject": {"Data": mail.subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": mail.body, "Charset": "UTF-8"}},
                }
            },
        )
