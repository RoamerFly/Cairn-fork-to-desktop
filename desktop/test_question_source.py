import unittest
from unittest.mock import patch
from question_source import Statement, prepare, NoRedirect

class SourceTests(unittest.TestCase):
    def test_description_only(self):
        p=Statement()
        p.feed('<header>ignore</header><div id="description-display"><p>A &amp; B<br/>line</p>'
               '<div>inner</div><script>bad</script></div><p>discussion</p>')
        self.assertTrue(p.complete)
        self.assertEqual(''.join(p.parts).strip(), 'A & B\nline\ninner')
        self.assertIsNone(NoRedirect().redirect_request())

    @patch('question_source.read_public',return_value='Text\nhttps://example.org/a?token=x')
    def test_official_only(self,read):
        state={}
        result=prepare('https://ctflearn.com/challenge/42\n请保留步骤', state, lambda _:None, False)
        read.assert_called_once_with('42')
        self.assertIn('Text',result)
        self.assertIn('请保留步骤',result)
        self.assertNotIn('token',result)
        self.assertIn('public_statement',state)

    @patch('question_source.read_public')
    def test_never_visit_other_targets(self,read):
        for value in ['http://127.0.0.1', 'https://ctflearn.com.evil/challenge/42',
                      'https://ctflearn.com/challenge/2?auth=private', 'https://user@ctflearn.com/challenge/9']:
            self.assertEqual(prepare(value+'\n查看图片',{},lambda _:None,True),'查看图片')
            with self.assertRaises(ValueError):
                prepare(value,{},lambda _:None,False)
        read.assert_not_called()
        read.return_value='Original text'
        body=prepare('https://ctflearn.com/challenge/42\n本地',{},lambda _:None,True)
        self.assertIn('Original text',body)
        self.assertIn('本地',body)
        read.assert_called_once_with('42')
