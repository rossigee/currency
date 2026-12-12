import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class QueueJobExtension(models.Model):
    _inherit = "queue.job"
    jobrunner_status = fields.Selection(
        [
            ("unknown", "Unknown"),
            ("active", "Active"),
            ("inactive", "Inactive"),
            ("disabled", "Disabled"),
        ],
        string="Job Runner Status",
        compute="_compute_jobrunner_status",
        store=False,
    )
    _jobrunner_trigger = fields.Datetime(compute="_compute_jobrunner_status")

    def _compute_jobrunner_status(self):
        """Compute job runner status for all records"""
        status = self._get_jobrunner_status()
        for record in self:
            record.jobrunner_status = status
            record._jobrunner_trigger = fields.Datetime.now()

    @api.model
    def _get_jobrunner_status(self):
        """Determine the current job runner status"""
        try:
            cron_enabled = (
                self.env["ir.config_parameter"]
                .sudo()
                .get_param("queue_job.cron.jobrunner", False)
            )
            if not cron_enabled:
                return "disabled"
            cron_job = (
                self.env["ir.cron"]
                .sudo()
                .search(
                    [
                        ("model_id.model", "=", "queue.job"),
                        ("function", "ilike", "jobrunner"),
                        ("active", "=", True),
                    ],
                    limit=1,
                )
            )
            if not cron_job:
                return "inactive"
            from datetime import datetime, timedelta

            recent_threshold = datetime.now() - timedelta(minutes=10)
            recent_jobs = (
                self.env["queue.job"]
                .sudo()
                .search(
                    [("state", "=", "done"), ("date_done", ">=", recent_threshold)],
                    limit=1,
                )
            )
            if recent_jobs:
                return "active"
            pending_jobs = (
                self.env["queue.job"]
                .sudo()
                .search([("state", "=", "pending")], limit=1)
            )
            if pending_jobs:
                return "inactive"
            else:
                return "active"
        except Exception as e:
            _logger.warning(f"Failed to determine job runner status: {e!s}")
            return "unknown"
