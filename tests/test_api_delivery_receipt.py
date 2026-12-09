import unittest
from liveclip.api_delivery_receipt import verify_message
class ReceiptTests(unittest.TestCase):
 def fixture(self):
  return {'ok':True,'data':{'messages':[{'message_id':'om_1','chat_id':'oc_external','sender':{'id':'ou_sender'},'deleted':False,'msg_type':'file','content':'<file key="file_1" name="batch.zip"/>'}]} }
 def test_exact_file(self):
  self.assertEqual(verify_message(self.fixture(),'om_1','oc_external','ou_sender',filename='batch.zip')['file_key'],'file_1')
 def test_wrong_chat_sender_name_and_deleted_rejected(self):
  for key,value in [('chat_id','oc_internal'),('sender',{'id':'other'}),('deleted',True),('content','<file key="file_1" name="different.zip"/>')]:
   data=self.fixture();data['data']['messages'][0][key]=value
   with self.assertRaises(ValueError):verify_message(data,'om_1','oc_external','ou_sender',filename='batch.zip')
 def test_error_and_missing_not_success(self):
  for data in ({'ok':False},{'ok':True,'data':{'messages':[]}}):
   with self.assertRaises(ValueError):verify_message(data,'om_1','oc_external','ou_sender',filename='batch.zip')
 def test_link_requires_exact_content(self):
  data=self.fixture();data['data']['messages'][0].update(msg_type='text',content='batch\nhttps://example.com/file')
  verify_message(data,'om_1','oc_external','ou_sender',text='batch\nhttps://example.com/file')
  with self.assertRaises(ValueError):verify_message(data,'om_1','oc_external','ou_sender',text='https://example.com/file')
