import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { RouterModule, Routes } from "@angular/router";
import { IonicModule } from "@ionic/angular";
import { SharedModule } from "src/app/shared/shared.module";
import { DataService } from "src/app/shared/components/shared/dataservice";
import { LiveDataService } from "src/app/edge/live/livedataservice";
import { SimulatorComponent } from "./simulator.component";

const routes: Routes = [
    {
        path: "",
        component: SimulatorComponent,
    },
];

@NgModule({
    declarations: [SimulatorComponent],
    imports: [CommonModule, IonicModule, SharedModule, RouterModule.forChild(routes)],
    exports: [SimulatorComponent],
    providers: [LiveDataService, { provide: DataService, useExisting: LiveDataService }],
})
export class SimulatorModule {}
