import re
from html.parser import HTMLParser
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = {'tag': '', 'attrs': {}, 'children': [], 'text': []}
        self.stack = [self.root]
        self.nodes = []
    def handle_starttag(self, tag, attrs):
        node = {'tag': tag, 'attrs': dict(attrs), 'children': [], 'text': []}
        self.stack[-1]['children'].append(node)
        self.nodes.append(node)
        if tag not in ('img', 'input', 'link', 'meta', 'br', 'hr'):
            self.stack.append(node)
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i]['tag'] == tag:
                self.stack = self.stack[:i]
                break
    def handle_data(self, data):
        for node in self.stack:
            node['text'].append(data)
    def with_class(self, value):
        return [n for n in self.nodes if value in n['attrs'].get('class', '').split()]


class HomeDashboardPolishTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser('polish-review', 'polish@example.test', 'test-only-password')
        self.client.force_login(user, backend='django.contrib.auth.backends.ModelBackend')
        self.response = self.client.get(reverse('internal:home'))
        self.html = self.response.content.decode()
        self.markup = Markup()
        self.markup.feed(self.html)

    def test_workspace_text_navigation_labels_and_personal_settings_gear(self):
        nav = self.markup.with_class('workspace-nav')[0]
        links = [n for n in nav['children'] if n['tag'] == 'a']
        labels = [''.join(next(child for child in n['children'] if 'nav-label' in child['attrs'].get('class', '').split())['text']).strip() for n in links]
        self.assertEqual(labels, ['Home', 'Tasks', 'Participants', 'Customers', 'Recruiting', 'Approvals', 'Events', 'Operations', 'SOPs', 'Reports & Analytics'])
        self.assertEqual(len(self.markup.with_class('nav-planned')), 0)
        for link in links:
            self.assertTrue(any(child['tag'] == 'svg' and child['attrs'].get('aria-hidden') == 'true' for child in link['children']))
        self.assertEqual([n['attrs']['href'] for n in links], [n['url'] for n in self.response.context['primary_navigation'] if not n.get('bottom') and not n.get('gear')])
        self.assertNotContains(self.response, 'nav-icon')
        gear = self.markup.with_class('sidebar-settings')
        self.assertEqual(len(gear), 1)
        self.assertEqual(gear[0]['attrs']['href'], reverse('internal:settings'))
        self.assertContains(self.response, '<span class="nav-label">Settings</span>')

    def test_business_panel_headings_and_real_secondary_actions(self):
        headers = self.markup.with_class('hv2-head')
        headings = [''.join(h['children'][0]['text']).strip() for h in headers]
        self.assertEqual(headings, ['Needs attention', 'Quick actions', 'Upcoming events', 'Recent activity'][:len(headings)])
        self.assertGreaterEqual(len(headings), 3)
        self.assertContains(self.response, reverse('operations:updates'))
        self.assertContains(self.response, reverse('internal:quick-actions-edit'))
        self.assertNotContains(self.response, 'class="dashboard-source-unavailable"')
        for source in ('home_work_state', 'home_events_state', 'home_intake_state', 'home_registration_state'):
            self.assertEqual(self.response.context[source], 'available')
        self.assertNotContains(self.response, 'Edit Options')

    def test_updates_empty_state_links_to_real_feed(self):
        notices = self.markup.with_class('hv2-activity-list')[0]['children']
        self.assertEqual(len([n for n in notices if n['tag'] == 'li']), 1)
        self.assertIn('Nothing new yet', ''.join(self.markup.with_class('hv2-activity-list')[0]['text']))
        self.assertNotIn('Open Notifications', ''.join(notices[0]['text']))
        self.assertContains(self.response, reverse('operations:updates'))
        self.assertNotContains(self.response, 'No updates connected in this visual preview.')
        self.assertNotContains(self.response, 'dashboard-update-list')
