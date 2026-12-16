import TabsLayout from '../app/(tabs)/_layout';
import AppointmentsScreen from '../app/(tabs)/appointments';
import BookLayout from '../app/(tabs)/book/_layout';
import ConfirmScreen from '../app/(tabs)/book/confirm';
import DoctorScreen from '../app/(tabs)/book/doctor/[id]';
import DoctorsScreen from '../app/(tabs)/book/doctors';
import DepartmentsScreen from '../app/(tabs)/book/index';
import SuccessScreen from '../app/(tabs)/book/success';
import HomeScreen from '../app/(tabs)/index';
import RootLayout from '../app/_layout';
import PhoneScreen from '../app/login';
import OtpScreen from '../app/otp';

/** Every route of the app, for renderRouter in tests. */
export const routes = {
  _layout: RootLayout,
  login: PhoneScreen,
  otp: OtpScreen,
  '(tabs)/_layout': TabsLayout,
  '(tabs)/index': HomeScreen,
  '(tabs)/appointments': AppointmentsScreen,
  '(tabs)/book/_layout': BookLayout,
  '(tabs)/book/index': DepartmentsScreen,
  '(tabs)/book/doctors': DoctorsScreen,
  '(tabs)/book/doctor/[id]': DoctorScreen,
  '(tabs)/book/confirm': ConfirmScreen,
  '(tabs)/book/success': SuccessScreen,
};
