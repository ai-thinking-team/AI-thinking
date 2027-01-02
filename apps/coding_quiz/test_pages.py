import json
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from apps.accounts.learners import account_key
from apps.accounts.models import Profile
from apps.code_runner.isolated import RunnerUnavailable
from apps.code_runner.languages import LANGUAGES

from . import problems, views
from .demo import add_submission, result
from .models import Submission
from .ranking import standings
from .statement import markup

User = get_user_model()
SUM = problems.find('io02')


class CodingTestCase(TestCase):
    def setUp(self):
        # A request leaves its language active for the thread, which would leak into the next test.
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

    def account(self, name, **options):
        return User.objects.create_user(name, password='trellis-garden-42', **options)

    def log_in(self, name='minh'):
        """Returns the key of the new account."""
        user = self.account(name)
        self.client.force_login(user)
        return account_key(user.pk)

    def speak(self, language):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language


class ExerciseListTests(CodingTestCase):
    def ids(self, **params):
        return [row['problem'].id for row in self.client.get(reverse('coding_quiz:home'), params).context['page']]

    def test_the_teaching_order_continues_over_the_pages(self):
        everything = [problem.id for group in problems.groups() for problem in group.problems]
        self.assertEqual(self.ids(), everything[:30])
        self.assertEqual(self.ids(page=2), everything[30:60])
        for order in ('nope', '-', '--name'):
            self.assertEqual(self.ids(order=order), everything[:30])

    def test_a_group_is_shown_on_one_page(self):
        longest = max(problems.groups(), key=lambda group: len(group.problems))
        self.assertGreater(len(longest.problems), 30)
        ids = [problem.id for problem in longest.problems]
        self.assertEqual(self.ids(group=longest.id), ids)
        page = self.client.get(reverse('coding_quiz:group', args=[longest.id])).context['page']
        self.assertEqual([row['problem'].id for row in page], ids)

    def test_filters(self):
        self.assertEqual(self.ids(q='IO02'), ['io02'])
        for title in ('tổng HAI số', 'sum of two', '2つの数の和'):
            self.assertIn('io02', self.ids(q=title))
        self.assertEqual(self.ids(q='no such exercise'), [])
        graphs = self.ids(group='graph')
        self.assertEqual({problems.find(name).group for name in graphs}, {'graph'})
        self.assertEqual({problems.find(name).level for name in self.ids(level='3')}, {3})
        self.assertEqual({problems.find(name).type for name in self.ids(type='math')}, {'math'})
        self.assertEqual(self.ids(group='nope', type='nope', level='9', status='nope'), self.ids())

    def test_the_status_belongs_to_the_learner(self):
        key = self.log_in()
        add_submission(key, 'io02')
        add_submission(key, 'io03', 1)
        add_submission('b' * 32, 'io04')

        self.assertEqual(self.ids(status='solved'), ['io02'])
        self.assertEqual(self.ids(status='tried'), ['io03'])
        self.assertEqual(self.ids(status='not_tried')[:2], ['io01', 'io04'])
        self.assertEqual(self.ids(order='-points')[:2], ['io02', 'io03'])
        self.assertEqual(self.ids(order='-status')[:2], ['io02', 'io03'])
        # Exercises nobody has handed in come last.
        self.assertEqual(self.ids(order='-rate')[:3], ['io02', 'io04', 'io03'])

    def test_a_group_has_its_own_page(self):
        page = self.client.get(reverse('coding_quiz:group', args=['graph']))
        self.assertContains(page, '<h1>Graphs and trees</h1>', html=True)
        self.assertEqual({row['problem'].group for row in page.context['page']}, {'graph'})
        self.assertEqual(self.client.get(reverse('coding_quiz:group', args=['nope'])).status_code, 404)

    def test_random_opens_an_exercise_that_matches(self):
        response = self.client.get(reverse('coding_quiz:home'), {'q': 'io02', 'random': '1'})
        self.assertRedirects(response, reverse('coding_quiz:exercise', args=['io02']))
        nothing = self.client.get(reverse('coding_quiz:home'), {'q': 'no such exercise', 'random': '1'})
        self.assertContains(nothing, 'No exercises match these filters.')

    def test_headings_pages_and_filters_keep_each_other(self):
        page = self.client.get(reverse('coding_quiz:home'), {'level': '2', 'order': 'name'})
        self.assertContains(page, 'aria-sort="ascending"', count=1)
        self.assertContains(page, 'href="?level=2&amp;order=-name"')
        self.assertContains(page, 'href="?level=2&amp;order=name&amp;page=2"')
        self.assertContains(page, '<input type="hidden" name="order" value="name">', html=True)

    def test_titles_have_the_language_of_the_menu(self):
        self.speak('vi')
        page = self.client.get(reverse('coding_quiz:home'))
        self.assertContains(page, 'Danh sách bài')
        self.assertContains(page, '<a href="/coding/exercises/io02/">Tổng hai số</a>', html=True)


class ExercisePageTests(CodingTestCase):
    url = reverse('coding_quiz:exercise', args=['io02'])

    def test_everything_has_the_language_chosen_in_settings(self):
        # What an earlier version stored for the exercises alone no longer counts.
        self.client.cookies['trellis_statement'] = 'ja'
        words = {
            'en': ('Limits', 'Programming language', 'Submit', 'Compiling…'),
            'vi': ('Giới hạn', 'Ngôn ngữ lập trình', 'Nộp bài', 'Đang biên dịch…'),
            'ja': ('制約', 'プログラミング言語', '提出', 'コンパイルしています…'),
        }
        for language, (limits, picker, submit, compiling) in words.items():
            with self.subTest(language=language):
                self.speak(language)
                page = self.client.get(self.url)
                self.assertContains(page, f'<title>{SUM.texts[language]["title"]} | Trellis</title>', html=True)
                self.assertContains(page, f'<h1>{SUM.texts[language]["title"]}</h1>', html=True)
                self.assertContains(page, f'<h2>{limits}</h2>', html=True)
                self.assertContains(page, f'<label for="language">{picker}</label>', html=True)
                self.assertContains(page, f'<button type="submit" form="program" id="submit">{submit}</button>', html=True)
                self.assertEqual(page.context['config']['text']['compiling'], compiling)
                for other in set(words) - {language}:
                    self.assertNotContains(page, SUM.texts[other]['title'])
                    self.assertNotContains(page, words[other][0])

    def test_answers_stay_on_the_server(self):
        problem = problems.find('dp12')
        page = self.client.get(reverse('coding_quiz:exercise', args=[problem.id]))
        config = page.context['config']
        self.assertEqual(config['samples'], problem.tests[:problem.samples])
        self.assertEqual(config['hidden'], [given for given, _expected in problem.tests[problem.samples:]])
        self.assertNotContains(page, problem.solution.splitlines()[-1])
        self.assertNotContains(page, problem.texts['en']['idea'])

    @override_settings(CODE_RUNNER_URL='https://runner.example.test')
    def test_an_isolated_runner_keeps_the_hidden_tests_to_itself(self):
        self.assertIsNone(self.client.get(self.url).context['config']['hidden'])

    def test_the_editor_gets_every_language_and_the_last_programs(self):
        self.assertIsNone(self.client.get(self.url).context['config']['account'])
        key = self.log_in()
        old = add_submission(key, 'io02', language='c', source='old c')
        add_submission(key, 'io02', language='python', source='python')
        add_submission(key, 'io02', language='c', source='new c')
        other = add_submission('b' * 32, 'io02', source='of someone else')

        config = self.client.get(self.url).context['config']
        self.assertEqual(set(config['languages']), set(LANGUAGES))
        self.assertEqual((config['latest'], config['programs']), ('c', {'c': 'new c', 'python': 'python'}))
        # Names the drafts in the browser.
        self.assertEqual(account_key(config['account']), key)
        self.assertNotIn('open', config)
        opened = self.client.get(self.url, {'from': old.pk}).context['config']
        self.assertEqual(opened['open'], {'language': 'c', 'source': 'old c'})
        for number in (other.pk, 'x', ''):
            self.assertNotIn('open', self.client.get(self.url, {'from': number}).context['config'])

    def test_unknown_exercises_are_not_found(self):
        for name in ('exercise', 'best'):
            self.assertEqual(self.client.get(reverse(f'coding_quiz:{name}', args=['nope'])).status_code, 404)

    def test_the_markup_of_a_statement(self):
        self.assertEqual(markup('a < `<b>`\n`x` & y'), 'a &lt; <code>&lt;b&gt;</code><br><code>x</code> &amp; y')


class SubmitTests(CodingTestCase):
    url = reverse('coding_quiz:submit', args=['io02'])

    def submit(self, answer=None, **data):
        return self.client.post(self.url, {
            'language': 'python', 'source': 'print(1)\r\n', 'results': json.dumps(answer or result(SUM, 99)), **data,
        })

    def test_the_answer_replaces_result_help_and_history(self):
        response = self.submit(result(SUM, 1))

        submission = Submission.objects.get()
        self.assertEqual((submission.learner, submission.source), (self.client.session.session_key, 'print(1)\n'))
        self.assertEqual((submission.verdict, submission.passed, submission.total), ('WA', 1, 8))
        for part in ('result', 'help', 'history'):
            self.assertContains(response, f'id="{part}"', count=1)
        self.assertContains(response, '1/8 tests')
        # The example that failed is shown, the hidden tests are not.
        self.assertContains(response, SUM.tests[1][0])
        self.assertNotContains(response, SUM.tests[3][0])

    def test_the_verdict_comes_from_the_server(self):
        wrong = result(SUM, 0) | {'verdict': 'AC', 'passed': 8}
        self.submit(wrong, verdict='AC')
        self.assertEqual(Submission.objects.get().verdict, 'WA')

    def test_what_cannot_be_judged_is_not_saved(self):
        for data in (
            {'results': ''}, {'results': 'nope'}, {'results': '{}'}, {'results': '[' * 100_000},
            {'results': json.dumps({'cases': []})}, {'language': 'cobol'}, {'source': ' \n'}, {'source': 'x' * 70_000},
        ):
            with self.subTest(data=str(data)[:60]):
                self.assertEqual(self.submit(**data).status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertFalse(Submission.objects.exists())

    def test_a_compiler_message_is_shown_as_text(self):
        response = self.submit({'errors': "main.cpp:1: '<b>' expected"}, language='cpp')
        self.assertContains(response, 'main.cpp:1: &#x27;&lt;b&gt;&#x27; expected')
        self.assertEqual(Submission.objects.get().verdict, 'CE')

    @override_settings(CODE_RUNNER_URL='https://runner.example.test')
    def test_an_isolated_runner_decides_alone(self):
        with patch.object(views, 'run_isolated', return_value=result(SUM, 3)) as run:
            self.submit(result(SUM, 99), language='java')
        self.assertEqual(run.call_args.kwargs, {
            'language': 'java', 'source': 'print(1)\n', 'inputs': [given for given, _expected in SUM.tests], 'seconds': 4,
        })
        self.assertEqual(Submission.objects.get().passed, 3)

        with patch.object(views, 'run_isolated', side_effect=RunnerUnavailable):
            self.assertContains(self.submit(), 'nothing could run it just now')
        self.assertEqual(Submission.objects.first().verdict, 'IE')


class SubmissionListTests(CodingTestCase):
    url = reverse('coding_quiz:submissions')

    def setUp(self):
        super().setUp()
        self.key = self.log_in()

    def listed(self, **params):
        return [row['submission'] for row in self.client.get(self.url, params).context['rows']]

    def test_everyone_sees_the_results_newest_first(self):
        mine = add_submission(self.key, 'io02', 4)
        guest = add_submission('b' * 32, 'io03')
        hidden = self.account('shy_learner')
        Profile.objects.create(user=hidden, in_ranking=False)
        anonymous = add_submission(account_key(hidden.pk), 'io02', language='java')

        page = self.client.get(self.url)

        self.assertEqual([row['submission'] for row in page.context['rows']], [anonymous, guest, mine])
        self.assertEqual([row['who'] for row in page.context['rows']], ['Anonymous', 'Guest', 'minh'])
        self.assertNotContains(page, 'shy_learner')
        # Programs are private.
        links = [reverse('coding_quiz:submission', args=[item.pk]) for item in (mine, guest, anonymous)]
        self.assertContains(page, links[0])
        for link in links[1:]:
            self.assertNotContains(page, link)
        self.assertEqual(self.listed(mine='1'), [mine])
        self.assertEqual(self.listed(problem='io02'), [anonymous, mine])
        self.assertEqual(self.listed(language='java'), [anonymous])
        self.assertEqual(self.listed(verdict='AC'), [anonymous, guest])
        self.assertEqual(len(self.listed(verdict='nope', language='nope', problem='nope')), 3)

    def test_the_counts_ignore_the_verdict_filter_only(self):
        for right in (99, 99, 0):
            add_submission(self.key, 'io02', right)
        add_submission('b' * 32, 'io02')
        context = self.client.get(self.url, {'mine': '1', 'verdict': 'WA'}).context
        self.assertEqual([(item['code'], item['count']) for item in context['verdicts']], [('AC', 2), ('WA', 1)])
        self.assertEqual((context['total'], len(context['rows'])), (3, 1))
        self.assertIn('mine=1&verdict=AC', context['verdicts'][0]['query'].replace('&amp;', '&'))

    def test_nothing_submitted_yet(self):
        for client in (self.client, Client()):
            for params in ({}, {'mine': '1'}):
                self.assertContains(client.get(self.url, params), 'Nothing submitted yet.')

    def test_the_program_opens_only_for_its_author(self):
        submission = add_submission(self.key, 'io02', 4, source='if 1 < 2: pass')
        url = reverse('coding_quiz:submission', args=[submission.pk])

        page = self.client.get(url)

        self.assertContains(page, 'if 1 &lt; 2: pass')
        self.assertContains(page, '4/8 tests')
        self.assertContains(page, '0.50 points')
        self.assertContains(page, f'{reverse("coding_quiz:exercise", args=["io02"])}?from={submission.pk}')
        other = Client()
        self.assertEqual(other.get(url).status_code, 404)
        other.force_login(self.account('lan'))
        self.assertEqual(other.get(url).status_code, 404)

    def test_an_exercise_that_was_taken_out_leaves_its_submissions(self):
        submission = add_submission(self.key, 'io02')
        Submission.objects.update(problem='gone01')
        self.assertContains(self.client.get(self.url), 'gone01')
        self.assertContains(self.client.get(reverse('coding_quiz:submission', args=[submission.pk])), 'gone01')
        self.assertEqual(standings(), [])

    def test_the_fastest_program_of_every_learner_is_the_best(self):
        slow = add_submission(self.key, 'io02', time_ms=30)
        fast = add_submission(self.key, 'io02', time_ms=5)
        guest = add_submission('b' * 32, 'io02', time_ms=9)
        add_submission('c' * 32, 'io02', 3, time_ms=1)

        page = self.client.get(reverse('coding_quiz:best', args=['io02']))

        self.assertEqual([row['submission'] for row in page.context['rows']], [fast, guest])
        self.assertNotIn(slow, page.context['rows'])
        self.assertContains(self.client.get(reverse('coding_quiz:best', args=['io03'])), 'Nobody has solved')

    def test_query_count_does_not_grow_with_the_rows(self):
        def queries(**params):
            # Browser session, account, verdict counts, page count, page, names.
            with self.assertNumQueries(6):
                self.client.get(self.url, params)

        add_submission(self.key, 'io02')
        queries()
        for name in ('lan', 'an', 'hoa'):
            add_submission(account_key(self.account(name).pk), 'io03')
        queries()


class RankingTests(CodingTestCase):
    url = reverse('coding_quiz:ranking')

    def setUp(self):
        super().setUp()
        self.minh, self.lan, self.an = (self.account(name) for name in ('minh', 'Lan', 'an'))

    def add(self, user, problem_id, right=99, **fields):
        return add_submission(account_key(user.pk), problem_id, right, **fields)

    def ranks(self):
        return [(row['rank'], row['username'], row['points'], row['solved']) for row in standings()]

    def test_the_best_submission_of_each_exercise_counts(self):
        self.add(self.minh, 'io02')
        self.add(self.minh, 'io02', 2)
        self.add(self.minh, 'io03', points=.4)
        self.add(self.lan, 'io02')
        self.add(self.lan, 'io03', points=.4)
        self.add(self.an, 'io02')
        add_submission('b' * 32, 'io02')

        self.assertEqual(self.ranks(), [(1, 'Lan', 1.4, 1), (1, 'minh', 1.4, 1), (3, 'an', 1, 1)])

    def test_no_points_no_place(self):
        self.add(self.minh, 'io02', 0)
        self.assertEqual(self.ranks(), [])
        self.assertContains(self.client.get(self.url), 'Nobody has earned points')

    def test_a_learner_can_leave_and_come_back(self):
        self.add(self.minh, 'io02')
        self.client.force_login(self.minh)
        choice = reverse('accounts:ranking')
        self.assertContains(self.client.get(self.url), '<strong>#1</strong>', html=True)

        self.assertRedirects(self.client.post(choice, {'show': '0'}), reverse('accounts:account'))
        self.assertEqual(self.ranks(), [])
        self.assertContains(self.client.get(self.url), 'You chose not to appear here.')
        self.assertContains(self.client.get(reverse('accounts:account')), 'You are not in the ranking')

        self.client.post(choice, {'show': '1'})
        self.assertEqual(len(self.ranks()), 1)
        self.assertEqual(Profile.objects.count(), 1)

    def test_only_the_account_itself_can_choose(self):
        choice = reverse('accounts:ranking')
        self.client.post(choice, {'show': '0'})
        self.assertFalse(Profile.objects.exists())
        self.client.force_login(self.minh)
        self.assertEqual(self.client.get(choice).status_code, 405)

    def test_searching_keeps_the_real_rank(self):
        self.add(self.minh, 'io02')
        self.add(self.lan, 'io02', 4)
        page = self.client.get(self.url, {'q': 'LA'})
        self.assertEqual([(row['rank'], row['username']) for row in page.context['page']], [(2, 'Lan')])
        self.assertContains(self.client.get(self.url, {'q': 'zzz'}), 'No username matches.')

    def test_signing_up_says_the_name_is_public(self):
        self.assertContains(self.client.get(reverse('accounts:signup')), 'Everyone can see your username')
