"""Verify an independently fetched API message; does not assert read/download status."""
import xml.etree.ElementTree as ET


def verify_message(response,message_id,chat_id,sender_id,*,filename=None,text=None):
    if (filename is None)==(text is None):raise ValueError('Exactly one expected content kind required')
    if not all(isinstance(v,str) and v for v in (message_id,chat_id,sender_id)):raise ValueError('Exact identities required')
    if response.get('ok') is not True:raise ValueError('API readback failed')
    rows=response.get('data',{}).get('messages',[])
    matches=[r for r in rows if r.get('message_id')==message_id]
    if len(matches)!=1:raise ValueError('Missing or ambiguous message')
    m=matches[0]
    if m.get('chat_id')!=chat_id or m.get('sender',{}).get('id')!=sender_id or m.get('deleted') is not False:
        raise ValueError('Recipient, sender or deletion state differs')
    result={'message_id':message_id,'chat_id':chat_id,'sender_id':sender_id,'message_exists':True,'recipient_read':None,'download_verified':False}
    if filename is not None:
        if m.get('msg_type')!='file':raise ValueError('File message required')
        try:node=ET.fromstring(m['content'])
        except (ET.ParseError,KeyError,TypeError) as e:raise ValueError('Invalid file content') from e
        if node.tag!='file' or node.get('name')!=filename or not node.get('key'):raise ValueError('Attachment identity differs')
        result.update(file_key=node.get('key'),filename=filename)
    else:
        if m.get('msg_type')!='text' or m.get('content')!=text:raise ValueError('Link message content differs')
        result['text']=text
    return result
